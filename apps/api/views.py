"""REST API (token auth) — for the mobile app, reseller integrations, and scripts.
    curl -H "Authorization: Token <token>" http://box/api/v1/stats/
"""
from django.db.models import Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action, api_view
from rest_framework.response import Response

from apps.billing.models import Sale
from apps.devices.models import Device
from apps.hotspot.models import Plan, Session, Voucher
from apps.hotspot.services.auth import close_session
from apps.hotspot.services.vouchers import create_batch
from apps.network.models import WanLink


class PlanSer(serializers.ModelSerializer):
    class Meta:
        model = Plan
        fields = ["id", "name", "price", "plan_type", "minutes", "validity_days", "data_mb", "down_kbps", "up_kbps",
                  "max_devices", "active"]


class VoucherSer(serializers.ModelSerializer):
    plan = serializers.StringRelatedField()
    seconds_left = serializers.SerializerMethodField()

    class Meta:
        model = Voucher
        fields = ["id", "code", "plan", "status", "price", "sold", "first_used_at", "expires_at", "used_seconds",
                  "used_bytes", "seconds_left", "customer_phone"]

    def get_seconds_left(self, o):
        return o.seconds_left()


class SessionSer(serializers.ModelSerializer):
    label = serializers.CharField(read_only=True)

    class Meta:
        model = Session
        fields = ["id", "label", "ip", "mac", "started_at", "seconds", "bytes_up", "bytes_down", "rate_down_bps",
                  "rate_up_bps", "down_kbps", "up_kbps", "throttled", "status"]


class DeviceSer(serializers.ModelSerializer):
    class Meta:
        model = Device
        fields = ["id", "name", "kind", "ip", "mac", "vendor", "model", "status", "latency_ms", "loss_pct", "last_seen",
                  "parent"]


class PlanViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Plan.objects.all()
    serializer_class = PlanSer


class VoucherViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = VoucherSer
    lookup_field = "code"

    def get_queryset(self):
        qs = Voucher.objects.select_related("plan")
        if self.request.query_params.get("status"):
            qs = qs.filter(status=self.request.query_params["status"])
        return qs

    @action(detail=False, methods=["post"])
    def generate(self, request):
        plan = get_object_or_404(Plan, pk=request.data.get("plan"))
        qty = int(request.data.get("quantity", 1))
        b = create_batch(plan=plan, quantity=qty, user=request.user, name=request.data.get("name", "API"))
        return Response({"batch": str(b.pk), "codes": list(b.vouchers.values_list("code", flat=True))},
                        status=status.HTTP_201_CREATED)


class SessionViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = SessionSer

    def get_queryset(self):
        return Session.objects.filter(status=self.request.query_params.get("status", "active")).select_related("voucher", "member")

    @action(detail=True, methods=["post"])
    def kick(self, request, pk=None):
        s = self.get_object()
        close_session(s, f"kicked via API by {request.user}")
        return Response({"ok": True})


class DeviceViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Device.objects.exclude(kind="client")
    serializer_class = DeviceSer


@api_view(["GET"])
def stats(request):
    today = timezone.localdate()
    s = Sale.objects.filter(created__date=today)
    return Response({
        "sales_today": s.aggregate(t=Sum("amount"))["t"] or 0, "sales_count_today": s.count(),
        "sessions_active": Session.objects.filter(status="active").count(),
        "vouchers_unused": Voucher.objects.filter(status="unused").count(),
        "wans": [{"name": w.name, "up": w.is_up, "rtt": w.last_rtt, "loss": w.last_loss} for w in WanLink.objects.all()],
        "devices_down": Device.objects.filter(status="down").count(),
    })
