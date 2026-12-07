"""
Mobile-money adapters. Each adapter implements:
    initiate(payment, return_url) -> dict(checkout_url=?, instructions=?, provider_ref=?)
    check(payment) -> "paid" | "pending" | "failed"
    verify_webhook(request) -> (reference, status) or None
The portal walled-garden must include the provider's checkout domain
(seeded by default for Wave and ModemPay).
"""
import hashlib
import hmac
import json
import logging
import time

import requests

log = logging.getLogger("ehs.payments")


class Gateway:
    def __init__(self, cfg):
        self.cfg = cfg

    def initiate(self, payment, return_url):
        raise NotImplementedError

    def check(self, payment):
        return payment.status

    def verify_webhook(self, request):
        return None


class SandboxGateway(Gateway):
    """Approves after a few seconds — lets you demo and test the full flow offline."""

    def initiate(self, payment, return_url):
        return {"instructions": f"SANDBOX: payment {payment.reference} will auto-approve in 5 seconds.",
                "provider_ref": f"SBX-{payment.reference}"}

    def check(self, payment):
        from django.utils import timezone
        return "paid" if (timezone.now() - payment.created).total_seconds() > 5 else "pending"


class WaveGateway(Gateway):
    BASE = "https://api.wave.com"

    def _h(self):
        return {"Authorization": f"Bearer {self.cfg.api_key}", "Content-Type": "application/json"}

    def initiate(self, payment, return_url):
        base = self.cfg.api_base or self.BASE
        body = {"amount": str(int(payment.amount)), "currency": "GMD", "client_reference": payment.reference,
                "success_url": return_url, "error_url": return_url}
        r = requests.post(f"{base}/v1/checkout/sessions", headers=self._h(), data=json.dumps(body), timeout=20)
        r.raise_for_status()
        js = r.json()
        return {"checkout_url": js.get("wave_launch_url"), "provider_ref": js.get("id")}

    def check(self, payment):
        if not payment.provider_ref:
            return "pending"
        base = self.cfg.api_base or self.BASE
        r = requests.get(f"{base}/v1/checkout/sessions/{payment.provider_ref}", headers=self._h(), timeout=20)
        if r.status_code != 200:
            return "pending"
        js = r.json()
        if js.get("payment_status") == "succeeded":
            return "paid"
        if js.get("checkout_status") == "expired":
            return "failed"
        return "pending"

    def verify_webhook(self, request):
        sig = request.headers.get("Wave-Signature", "")
        parts = dict(p.split("=", 1) for p in sig.split(",") if "=" in p)
        ts, v1 = parts.get("t"), parts.get("v1")
        if not (ts and v1 and self.cfg.webhook_secret):
            return None
        mac = hmac.new(self.cfg.webhook_secret.encode(), ts.encode() + request.body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(mac, v1) or abs(time.time() - int(ts)) > 600:
            return None
        data = json.loads(request.body).get("data", {})
        status = "paid" if data.get("payment_status") == "succeeded" else "pending"
        return data.get("client_reference"), status


class ModemPayGateway(Gateway):
    """
    ModemPay (Gambia) — payment-intent style API. Endpoint paths are configurable
    via `api_base`; confirm against your ModemPay dashboard docs before go-live.
    """
    BASE = "https://api.modempay.com/api/v1"

    def _h(self):
        return {"Authorization": f"Bearer {self.cfg.api_secret or self.cfg.api_key}", "Content-Type": "application/json"}

    def initiate(self, payment, return_url):
        base = self.cfg.api_base or self.BASE
        body = {"amount": float(payment.amount), "currency": "GMD", "customer_phone": payment.phone,
                "return_url": return_url, "metadata": {"reference": payment.reference}}
        r = requests.post(f"{base}/payments", headers=self._h(), data=json.dumps(body), timeout=20)
        r.raise_for_status()
        js = r.json().get("data", r.json())
        return {"checkout_url": js.get("payment_link") or js.get("link"), "provider_ref": js.get("id", "")}

    def check(self, payment):
        if not payment.provider_ref:
            return "pending"
        base = self.cfg.api_base or self.BASE
        r = requests.get(f"{base}/payments/{payment.provider_ref}", headers=self._h(), timeout=20)
        if r.status_code != 200:
            return "pending"
        js = r.json().get("data", r.json())
        st = (js.get("status") or "").lower()
        return "paid" if st in ("successful", "succeeded", "completed", "paid") else (
            "failed" if st in ("failed", "cancelled", "expired") else "pending")

    def verify_webhook(self, request):
        sig = request.headers.get("X-ModemPay-Signature", "")
        if not self.cfg.webhook_secret:
            return None
        mac = hmac.new(self.cfg.webhook_secret.encode(), request.body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(mac, sig):
            return None
        js = json.loads(request.body)
        data = js.get("data", js)
        ref = (data.get("metadata") or {}).get("reference")
        st = (data.get("status") or "").lower()
        return ref, "paid" if st in ("successful", "succeeded", "completed", "paid") else "pending"


class WebhookGateway(Gateway):
    """Any provider/USSD aggregator: they POST {reference, status} signed with HMAC-SHA256 (X-EHS-Signature)."""

    def initiate(self, payment, return_url):
        return {"instructions": f"Pay {payment.amount:g} and quote reference {payment.reference}."}

    def verify_webhook(self, request):
        sig = request.headers.get("X-EHS-Signature", "")
        mac = hmac.new((self.cfg.webhook_secret or "").encode(), request.body, hashlib.sha256).hexdigest()
        if not self.cfg.webhook_secret or not hmac.compare_digest(mac, sig):
            return None
        js = json.loads(request.body)
        return js.get("reference"), "paid" if js.get("status") == "paid" else "pending"


ADAPTERS = {"sandbox": SandboxGateway, "wave": WaveGateway, "modempay": ModemPayGateway, "webhook": WebhookGateway}


def adapter_for(gw):
    return ADAPTERS[gw.kind](gw)
