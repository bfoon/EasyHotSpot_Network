"""Text messages from the box, with the account from System › Text messages. send(to, text) for every feature.

An Android phone with a SIM card (the free app “SMS Gateway for Android”) sends over the shop's own network: it works when
the internet line is down, which is when an alert matters most."""
import json
import re
from urllib.parse import quote, urlsplit

from django.db.models import F

from ..models import SmsSettings
from . import phones
from .net import SendError, ask, busy, data
from .whatsapp import twilio_post

PRESETS = {
    "phone": {"name": "A phone with a SIM card", "icon": "bi-phone",
              "say": "An old Android phone sends the texts from its own SIM, at your operator's price. Works without internet.",
              "steps": ["Install the free app SMS Gateway for Android (sms-gate.app) on a phone with a SIM card and credit.",
                        "Connect the phone to the shop's Wi-Fi and to a charger. In the app switch on Local server and press the button to go online.",
                        "The app shows its address, user name and password: copy them here.",
                        "Give the phone a fixed address (DHCP & DNS), so it stays the same."], "link": "https://sms-gate.app/"},
    "africastalking": {"name": "Africa's Talking", "icon": "bi-globe-europe-africa", "say": "A service for many African countries. You pay per text.",
                       "steps": ["Make an account on africastalking.com and an app in it.", "Copy the app's user name and make an API key under Settings.",
                                 "A name of your own as the sender must be registered with them first; empty uses theirs."], "link": "https://account.africastalking.com/"},
    "twilio": {"name": "Twilio", "icon": "bi-cloud", "say": "Works in almost every country. You pay per text.",
               "steps": ["In the Twilio console copy the Account SID and the Auth Token.", "Buy a number that can send SMS and put it here as the sender.",
                         "Allow your country under Messaging › Settings › Geo permissions."], "link": "https://console.twilio.com/"},
    "http": {"name": "Another service", "icon": "bi-plug", "say": "Any SMS provider with a web address (HTTP API): your operator, a reseller…",
             "steps": ["Ask the provider for the address that sends a text.", "Put {to} and {text} where the number and the message go, and {key} for the password or key.",
                       "If they want the data posted, fill in what is posted too; JSON works."], "link": ""}}
GSM = set("@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà^{}\\[~]|€")
PLAIN = {"—": "-", "–": "-", "…": "...", "“": '"', "”": '"', "’": "'", "‘": "'", "›": ">", "·": "-", "→": "->", "•": "-", "\u00a0": " ", "×": "x", "°": " deg "}


def account():
    return SmsSettings.get()


def ready(s=None):
    s = s or account()
    return bool(s.enabled and (s.url if s.provider in ("phone", "http") else s.account and s.secret_enc))


def fit(text, limit=300):
    """Short and in letters every phone and the cheap alphabet have: an emoji alone makes a text cost double."""
    for a, b in PLAIN.items():
        text = text.replace(a, b)
    text = "".join(c for c in text if c in GSM or c.isalpha())
    text = re.sub(r"[ \t]+", " ", re.sub(r"\s*\n\s*", "\n", text)).strip()
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def send(to, text, s=None):
    s = s or account()
    if not s.enabled:
        raise SendError("Text messages are not set up (System › Text messages).")
    n = phones.number(to, s.country)
    if not n:
        raise SendError(f"“{to}” is no phone number.")
    {"phone": _phone, "africastalking": _at, "twilio": _twilio, "http": _http}[s.provider](s, n, fit(text))
    SmsSettings.objects.filter(pk=s.pk).update(sent=F("sent") + 1, last_error="")


def _base(url):
    u = url.strip().rstrip("/")
    if "://" not in u:
        u = "http://" + u
    p = urlsplit(u)
    return f"{p.scheme}://{p.netloc}{'' if p.port else ':8080' if p.scheme == 'http' else ''}{p.path}"


def _phone(s, n, text):
    r = ask("POST", _base(s.url) + "/messages", "The phone", json={"textMessage": {"text": text}, "phoneNumbers": [n]}, auth=(s.account, s.secret), timeout=15)
    if r.status_code == 404:                                   # an older version of the app
        r = ask("POST", _base(s.url) + "/message", "The phone", json={"message": text, "phoneNumbers": [n]}, auth=(s.account, s.secret), timeout=15)
    if r.status_code == 401:
        raise SendError("The phone does not accept the user name and password: copy them again from the app.")
    if r.status_code >= 400:
        raise SendError(f"The phone answered with an error ({r.status_code}): {str(data(r).get('message') or '')[:120]}", again=busy(r))


def _at(s, n, text):
    base = "https://api.sandbox.africastalking.com" if s.account == "sandbox" else "https://api.africastalking.com"
    head = {"apiKey": s.secret, "Accept": "application/json"}
    form = {"username": s.account, "to": n, "message": text, **({"from": s.sender} if s.sender else {})}
    r = ask("POST", f"{base}/version1/messaging", "Africa's Talking", headers=head, data=form)
    if r.status_code in (404, 405, 410) and s.account != "sandbox":      # their newer address, should this one go one day
        r = ask("POST", f"{base}/version1/messaging/bulk", "Africa's Talking", headers=head,
                json={"username": s.account, "message": text, "phoneNumbers": [n], **({"senderId": s.sender} if s.sender else {})})
    if r.status_code in (401, 403):
        raise SendError("Africa's Talking does not accept the user name and API key (a new key takes a few minutes to work).")
    if r.status_code >= 400:
        raise SendError(f"Africa's Talking refused it: {(r.text or '')[:160]}", again=busy(r))
    d = data(r).get("SMSMessageData") or {}
    got = (d.get("Recipients") or [{}])[0]
    if got.get("statusCode") not in (100, 101, 102):
        why = {"InsufficientBalance": "there is no credit left on the account.", "InvalidSenderId": "the sender name is not registered with them.",
               "InvalidPhoneNumber": "the number is not valid.", "UserInBlacklist": "this person asked them not to get texts.",
               "UnsupportedNumberType": "they do not serve this number."}.get(got.get("status"))
        raise SendError("Africa's Talking: " + (why or str(got.get("status") or d.get("Message") or "it was not sent")[:160]))


def _twilio(s, n, text):
    d = {"To": n, "Body": text}
    d["MessagingServiceSid" if s.sender.startswith("MG") else "From"] = s.sender
    twilio_post(s, d)


def _http(s, n, text):
    def fill(t, enc):
        return re.sub(r"\{(to|number|text|key|user|from)\}", lambda m: enc({"to": n, "number": n[1:], "text": text, "key": s.secret, "user": s.account,
                                                                             "from": s.sender}[m.group(1)]), t)
    if not re.match(r"^https?://[^/\s]+", s.url or "") or "{" in urlsplit(s.url).netloc:
        raise SendError("The address of the SMS service must start with https:// (or http://).")
    url = fill(s.url, lambda v: quote(v, safe=""))
    body = (s.body or "").strip()
    if not body:
        r = ask("GET", url, "The SMS service")
    elif body.startswith(("{", "[")):
        r = ask("POST", url, "The SMS service", data=fill(body, lambda v: json.dumps(v)[1:-1]).encode(),
                headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {s.secret}"} if s.secret and "{key}" not in s.url + body else {})})
    else:
        r = ask("POST", url, "The SMS service", data=fill(body, lambda v: quote(v, safe="")).encode(),
                headers={"Content-Type": "application/x-www-form-urlencoded"})
    if r.status_code >= 300:
        said = re.sub(r"<[^>]+>|\s+", " ", r.text or "")[:120]
        raise SendError(f"The SMS service refused it ({r.status_code}): {said.replace(s.secret, '…') if s.secret else said}", again=busy(r))
