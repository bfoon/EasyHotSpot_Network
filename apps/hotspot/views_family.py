"""/hotspot/family/ — family memberships: their devices, home and away, and which ones look shared."""
from django.contrib import messages
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View

from apps.core.models import audit

from .models import Member, Plan, Session
from .services import family
from .services.wifilock import norm_mac

MB = family.MB


def _row(m, now):
    score, reasons = family.sharing(m, now)
    left = family.away_left(m)
    seats = m.seats or []
    home = sum(s.get("home") or 0 for s in seats)
    away = sum(s.get("away") or 0 for s in seats)
    return {"m": m, "score": score, "reasons": reasons, "seats": len(seats), "max": m.plan.max_devices,
            "away_used": m.away_bytes or 0, "away_cap": m.plan.away_mb * MB, "away_left": left,
            "away_pct": min(100, int(100 * (m.away_bytes or 0) / (m.plan.away_mb * MB))) if m.plan.away_mb else 0,
            "out": family.away_out(m), "home_name": family.place_name(m.home), "home_b": home, "away_b": away,
            "refills": family.refills_at(m)}


class FamilyView(View):
    def get(self, request):
        now = timezone.now()
        members = Member.objects.filter(plan__family=True).select_related("plan")
        rows = sorted((_row(m, now) for m in members), key=lambda r: (-r["score"], r["m"].username))
        plans = Plan.objects.filter(family=True)
        refused = sum(1 for r in rows for x in (r["m"].family_log or [])
                      if x.get("kind") == "refused" and x.get("at", "") >= (now - timezone.timedelta(days=7)).isoformat())
        return render(request, "hotspot/family.html", {
            "rows": rows, "plans": plans, "other_plans": Plan.objects.filter(family=False, active=True).exclude(max_devices__lte=1),
            "refused": refused, "flagged": sum(1 for r in rows if r["score"] >= 40),
            "out": sum(1 for r in rows if r["out"]), "title": "Family & sharing"})


class FamilyMemberView(View):
    def get(self, request, pk):
        m = get_object_or_404(Member.objects.select_related("plan"), pk=pk)
        now = timezone.now()
        online = {s.mac: s for s in Session.objects.filter(member=m, status="active").select_related("nas")}
        kept = family.kept(m)
        seats = []
        for s in family.ranked(m):
            seats.append({**s, "online": online.get(s["mac"]), "kept": s["mac"] in kept,
                          "total": (s.get("home") or 0) + (s.get("away") or 0)})
        top = max([x["total"] for x in seats] + [1])
        return render(request, "hotspot/family_member.html", {
            "m": m, "r": _row(m, now), "seats": seats, "top": top, "keep": family.keep_count(m),
            "choices": family.home_choices(), "next_swap": family.next_swap(m, now), "now": now,
            "title": f"{m.username} — family"})

    def post(self, request, pk):
        m = get_object_or_404(Member.objects.select_related("plan"), pk=pk)
        a = request.POST.get("action", "")
        mac = norm_mac(request.POST.get("mac", ""))
        s = family.seat(m, mac) if mac else None
        fields = {"seats"}
        if a == "home":
            m.home = request.POST.get("home", "")[:60]
            family._log(m, "home", "", f"home set to {family.place_name(m.home)} by {request.user}")
            fields |= {"home", "family_log"}
            messages.success(request, f"Home: {family.place_name(m.home)}.")
        elif a == "rename" and s:
            s["name"] = request.POST.get("name", "").strip()[:40]
        elif a == "pin" and s:
            s["pin"] = not s.get("pin")
            messages.success(request, f"{family._name(s)} {'always keeps working at home' if s['pin'] else 'unpinned'}.")
        elif a == "free" and s:
            m.seats = [x for x in m.seats if x["mac"] != mac]
            family._log(m, "free", mac, f"seat freed by {request.user}")
            fields |= {"family_log"}
            from .services.auth import close_session
            for sess in Session.objects.filter(member=m, status="active", mac=mac):
                if sess.nas_id:
                    from apps.mikrotik.services.radius import disconnect
                    disconnect(sess, "seat freed")
                else:
                    close_session(sess, "seat freed")
            messages.success(request, "Seat freed: the next new device takes it.")
        elif a == "topup":
            mb = max(0, min(100000, int(request.POST.get("mb") or 0)))
            m.away_bytes = max(0, (m.away_bytes or 0) - mb * MB)
            family._log(m, "topup", "", f"{mb} MB away data given by {request.user}")
            fields = {"away_bytes", "family_log"}
            messages.success(request, f"{mb} MB more away data for this period.")
        elif a == "refill":
            m.away_bytes, m.away_since = 0, timezone.now()
            for x in m.seats or []:
                x["away"] = 0
            family._log(m, "refill", "", f"away data refilled by {request.user}")
            fields |= {"away_bytes", "away_since", "family_log"}
            messages.success(request, "Away data refilled; a new period starts now.")
        Member.objects.filter(pk=m.pk).update(**{f: getattr(m, f) for f in fields})
        audit(request, f"family-{a}", m)
        return redirect(f"/hotspot/family/{m.pk}/")
