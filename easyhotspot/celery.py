import os

from celery import Celery
from celery import Task
from celery.signals import worker_ready
from celery.schedules import crontab

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "easyhotspot.settings")


class ModuleTask(Task):
    """Background jobs of a switched-off module are skipped (see apps.core.modules).

    A scheduled job that is still running when its next turn comes is not started a second time: found on
    boxes that "froze" — a once-a-minute router poll that took two minutes (routers offline) started again and
    again until every worker was busy with it and usage, expiry and payments stopped."""

    def __call__(self, *args, **kwargs):
        try:
            from apps.core.modules import enabled_keys, module_for_task
            key = module_for_task(self.name)
            if key and key not in enabled_keys():
                return {"skipped": f"module {key} is off"}
        except Exception:     # never let the gate itself break a job
            pass
        lock = None
        req = self.request              # only a turn run by a worker (not a direct call from the console, a test)
        if not args and not kwargs and self.name in SCHEDULED and not req.called_directly and not req.is_eager:
            try:
                from django.core.cache import cache
                lock = f"celery:running:{self.name}"
                if not cache.add(lock, 1, SCHEDULED[self.name]):
                    return {"skipped": "still running"}
            except Exception:
                lock = None
        try:
            return super().__call__(*args, **kwargs)
        finally:
            if lock:
                try:
                    from django.core.cache import cache
                    cache.delete(lock)
                except Exception:
                    pass

app = Celery("easyhotspot", task_cls="easyhotspot.celery:ModuleTask")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

app.conf.beat_schedule = {
    "shop-evening": {"task": "apps.shop.tasks.evening", "schedule": crontab(hour=19, minute=12)},   # what runs out, once a day
    "pocket-look": {"task": "apps.pocket.tasks.look", "schedule": 60.0},            # new photos: place, colour, sharpness, twins
    "pocket-words": {"task": "apps.pocket.tasks.words", "schedule": 600.0},       # …and what is on them, for who switched that on
    "chat-minute": {"task": "apps.chat.tasks.minute", "schedule": 60.0},            # sent later, reminders, messages that vanish, calls nobody took
    "chat-line": {"task": "apps.chat.tasks.line", "schedule": 300.0},               # the phones' open line runs
    "meetings-minute": {"task": "apps.meetings.tasks.minute", "schedule": 60.0},    # minutes that wait for the pen, meetings nobody finished
    "meetings-listen": {"task": "apps.meetings.tasks.listen", "schedule": 300.0},   # the ears run while they are needed
    "flows-tick": {"task": "apps.flows.tasks.tick", "schedule": 60.0},             # requests over their time, reminders, signatures that came back
    "outside-tick": {"task": "apps.outside.tasks.tick", "schedule": 120},          # the box open from anywhere: closes in time
    # Hotspot accounting: usage counters, expiry, quotas, FUP, idle timeouts
    "hotspot-accounting": {"task": "apps.hotspot.tasks.accounting_tick", "schedule": 20.0},
    # Re-assert kernel state from the database (DB is the source of truth)
    "hotspot-reconcile": {"task": "apps.hotspot.tasks.reconcile_kernel", "schedule": 300.0},
    "hotspot-expire-vouchers": {"task": "apps.hotspot.tasks.expire_vouchers", "schedule": 600.0},
    # Hotspot › IP bindings: time limits, end dates and daily hours (on the box and on every MikroTik)
    "hotspot-bindings": {"task": "apps.hotspot.tasks.bindings_tick", "schedule": 60.0},
    # Members: older members' passwords, learnt so routers that send them hashed (CHAP) can log them in
    "hotspot-members-passwords": {"task": "apps.hotspot.tasks.members_passwords", "schedule": 300.0},
    "billing-check-payments": {"task": "apps.billing.tasks.poll_pending_payments", "schedule": 30.0},
    "billing-daily-report": {"task": "apps.billing.tasks.daily_report", "schedule": crontab(hour=21, minute=55)},
    "monitor-collect": {"task": "apps.monitoring.tasks.collect_system", "schedule": 30.0},
    "monitor-wan-events": {"task": "apps.monitoring.tasks.collect_wan_state", "schedule": 15.0},
    "monitor-rollup": {"task": "apps.monitoring.tasks.rollup_and_prune", "schedule": crontab(minute=7)},
    "devices-ping": {"task": "apps.devices.tasks.ping_all_devices", "schedule": 60.0},
    "network-dhcp-watch": {"task": "apps.network.tasks.watch_dhcp", "schedule": 900.0},
    # Network › Doctor & tools: the lines' own speed tests, when the owner asked for them (every N hours)
    "network-speedtest": {"task": "apps.network.tasks.scheduled_speedtest", "schedule": 900.0},
    "devices-discover": {"task": "apps.devices.tasks.passive_discovery", "schedule": 300.0},
    # Devices › TP-Link fleet: health of the routers' pages, the hourly scan, inventories (services/tplink/fleet.py)
    "devices-tplink": {"task": "apps.devices.tasks.tplink_tick", "schedule": 300.0},
    "devices-config-backup": {"task": "apps.devices.tasks.backup_device_configs", "schedule": crontab(hour=2, minute=30)},
    "taptap-heartbeat": {"task": "apps.taptap.tasks.taptap_heartbeat", "schedule": 20.0},
    # TapTap fleet: on TapTap's map of boxes (working, version, up to date) + help requests both ways; due every
    # 10 minutes, at once when something waits to be sent (apps/taptap/fleet.py)
    "taptap-fleet": {"task": "apps.taptap.tasks.taptap_fleet", "schedule": 60.0},
    # System › Terminal: the rules made there (`every 10m …`, apps/core/ehs_rules.py)
    "terminal-rules": {"task": "apps.core.tasks.terminal_rules", "schedule": 60.0},
    # System › Clean-up: the safe clean-ups by themselves — daily, and when the disk runs low (apps/core/cleanup.py)
    "cleanup": {"task": "apps.core.tasks.cleanup_tick", "schedule": 900.0},
    # System › Resources: customers, AI, web apps, builds — who goes first now; idle apps sleep (apps/core/resources.py)
    "resources": {"task": "apps.core.tasks.resources_tick", "schedule": 60.0},
    "ros-scheduler": {"task": "apps.taptap.tasks.ros_scheduler_tick", "schedule": 30.0},
    # EasyHotSpot Shield
    "security-expire-blocks": {"task": "apps.security.tasks.expire_blocks", "schedule": 60.0},
    "security-sync-blocks": {"task": "apps.security.tasks.sync_blocks", "schedule": 600.0},
    "security-geo": {"task": "apps.security.tasks.geo_tick", "schedule": 60.0},     # country blocking
    "security-sentinel": {"task": "apps.security.tasks.sentinel", "schedule": 60.0},
    "security-posture": {"task": "apps.security.tasks.posture_scan", "schedule": crontab(minute=23)},
    "security-rules": {"task": "apps.security.tasks.update_rules", "schedule": crontab(hour=4, minute=41)},
    "security-prune": {"task": "apps.security.tasks.prune", "schedule": crontab(hour=3, minute=51)},
    "security-advisor": {"task": "apps.security.tasks.advisor_scan", "schedule": crontab(minute="11,41")},
    "security-malware-rescan": {"task": "apps.security.tasks.malware_rescan", "schedule": crontab(hour=2, minute=17)},
    "security-malware-system": {"task": "apps.security.tasks.malware_system_scan", "schedule": crontab(hour=3, minute=7)},
    "security-malware-hunt": {"task": "apps.security.tasks.malware_hunt", "schedule": crontab(hour="*/6", minute=37)},
    # AI missions (bring-your-own LLM)
    "ai-missions": {"task": "apps.ai.tasks.run_due_missions", "schedule": 60.0},
    "ai-knowledge": {"task": "apps.ai.tasks.knowledge_index", "schedule": 1800.0},
    "updates-tick": {"task": "apps.updates.tasks.tick", "schedule": crontab(minute="*/5")},
    # Self-healing: the owner's choices and the app's facts to the root agent, what it did to the owner
    # (agent/heal.py does the work — it keeps going when the jobs are the thing that is stuck)
    "healing-tick": {"task": "apps.healing.tasks.tick", "schedule": 60.0},
    # Print server: hold-expiry, printer health/toner, monthly statements (the job pipeline is ehs-printd)
    "printing-housekeeping": {"task": "apps.printing.tasks.housekeeping", "schedule": 120.0},
    "printing-market": {"task": "apps.printing.tasks.market_tick", "schedule": 60.0},
    "printing-health": {"task": "apps.printing.tasks.printer_health", "schedule": 300.0},
    "printing-statements": {"task": "apps.printing.tasks.monthly_statements", "schedule": crontab(day_of_month=1, hour=6, minute=12)},
    # Phone app tunnel: live peer status, relay keep-alive; reachability (port opening on the ISP router)
    "link-tick": {"task": "apps.link.tasks.tick", "schedule": 60.0},
    "link-reach": {"task": "apps.link.tasks.reach", "schedule": crontab(minute="*/30")},
    "link-app": {"task": "apps.link.tasks.app_fetch", "schedule": crontab(hour="*/6", minute=37)},
    # MikroTik controller: router health (one API call each) and silent-router cleanup
    "mikrotik-poll": {"task": "apps.mikrotik.tasks.poll", "schedule": 60.0},
    # MikroTik configuration versions: a commit whenever a router's configuration changes (its change history)
    "mikrotik-config-versions": {"task": "apps.mikrotik.tasks.watch_configs", "schedule": 120.0},
    # MikroTik Shield: known attacker networks daily; traffic numbers kept 48 h
    "mikrotik-threats": {"task": "apps.mikrotik.tasks.refresh_threats", "schedule": crontab(hour=4, minute=41)},
    "mikrotik-flows-cleanup": {"task": "apps.mikrotik.tasks.flows_cleanup", "schedule": crontab(minute=23)},
    "appliance-backup": {"task": "apps.backup.tasks.scheduled_backup", "schedule": crontab(hour=3, minute=15)},
    # Help: notice what an update changed in the manual, and have its PDF ready
    "help-check-manual": {"task": "apps.help.tasks.check_manual", "schedule": crontab(minute=17)},
    # Traffic analytics (module "analytics", off by default): the box's traffic each minute, hourly history
    "analytics-collect": {"task": "apps.analytics.tasks.collect", "schedule": 60.0},
    "analytics-rollup": {"task": "apps.analytics.tasks.rollup", "schedule": crontab(minute=3)},
    # EHS Social: catch up with the other boxes and make blocks (every 10 s); check the copy for tampering (hourly)
    "social-heartbeat": {"task": "apps.social.tasks.heartbeat", "schedule": 10.0},
    "social-check": {"task": "apps.social.tasks.check", "schedule": crontab(minute=41)},
    # File server: trash, abandoned uploads, drive checks (hourly); drive fill history (daily)
    "files-housekeeping": {"task": "apps.files.tasks.housekeeping", "schedule": crontab(minute=29)},
    "files-daily": {"task": "apps.files.tasks.daily", "schedule": crontab(hour=23, minute=47)},
    # EasySign: seal the ledger, finish signed documents, witness other EasySign servers (each minute); full check hourly
    "easysign-tick": {"task": "apps.easysign.tasks.tick", "schedule": 60.0},
    "easysign-check": {"task": "apps.easysign.tasks.check", "schedule": crontab(minute=43)},
    # CCTV (module "cctv", off by default): arming schedules + night vision each minute; disks and age limits
    "cctv-minute": {"task": "apps.cctv.tasks.minute", "schedule": 60.0},
    "cctv-housekeeping": {"task": "apps.cctv.tasks.housekeeping", "schedule": 600.0},
    # Sense (IoT, access, attendance; module "iot", off by default): time triggers, presence, silent sensors
    "iot-minute": {"task": "apps.iot.tasks.minute", "schedule": 60.0},
    "iot-housekeeping": {"task": "apps.iot.tasks.housekeeping", "schedule": crontab(hour=3, minute=37)},
    # Proxy & cache: forget old per-site figures and credits nobody will use
    "proxy-housekeeping": {"task": "apps.proxy.tasks.housekeeping", "schedule": crontab(hour=3, minute=47)},
    # EHS Talk: the call server follows numbers and plans, the call log, partner sites, waiting messages
    "talk-sync": {"task": "apps.talk.tasks.sync", "schedule": 30.0},
    "talk-partners": {"task": "apps.talk.tasks.partners", "schedule": 300.0},
    "talk-housekeeping": {"task": "apps.talk.tasks.housekeeping", "schedule": crontab(hour=3, minute=53)},
    # Backup & recovery: start due jobs each minute; at night check, clean up, and (Sundays) try a restore
    "vault-minute": {"task": "apps.vault.tasks.minute", "schedule": 60.0},
    "vault-nightly": {"task": "apps.vault.tasks.nightly", "schedule": crontab(hour=4, minute=10)},
    # Code & pipelines: scheduled pipelines and mirrors
    "notices-due": {"task": "apps.notices.tasks.send_due", "schedule": 60.0},
    # Easy, the furry friend: whose newspaper is due?
    # Easy's agents: a cheap look for those who watch; the AI only when something happened
    "agents-tick": {"task": "apps.agents.tasks.tick", "schedule": 30.0},
    "knock-tick": {"task": "apps.knock.tasks.tick", "schedule": 60.0},
    "beside-tidy": {"task": "apps.beside.tasks.tidy", "schedule": crontab(hour=4, minute=47)},
    "fleet-tick": {"task": "apps.fleet.tasks.tick", "schedule": 60.0},
    "fleet-traccar": {"task": "apps.fleet.tasks.traccar", "schedule": 30.0},
    "insight-morning": {"task": "apps.insight.tasks.morning", "schedule": crontab(minute="*/5")},   # whose morning is due?
    "agents-tidy": {"task": "apps.agents.tasks.tidy", "schedule": crontab(hour=4, minute=41)},
    "ide-tidy": {"task": "apps.ide.tasks.tidy", "schedule": 86400.0},
    "buddy-morning": {"task": "apps.buddy.tasks.morning", "schedule": 300.0},
    # Code security: a project that was never looked at, or not for a week
    "codeintel-round": {"task": "apps.codeintel.tasks.round", "schedule": 600.0},
    "forge-minute": {"task": "apps.forge.tasks.minute", "schedule": 60.0},
    "forge-workspaces": {"task": "apps.forge.tasks.workspaces_rest", "schedule": 300.0},
    "forge-ssh-keys": {"task": "apps.forge.tasks.ssh_keys_sync", "schedule": crontab(hour=5, minute=13)},
    # Docker apps & build tools: each app's CPU / memory every minute, its page every 2, the catalog of tools every
    # 6 hours (new tools without a box update), the clean-up (and Sunday's newer tool builds) at night
    "docker-sample": {"task": "apps.docker.tasks.sample", "schedule": 60.0},
    "docker-health": {"task": "apps.docker.tasks.health_round", "schedule": 120.0},
    "docker-catalog": {"task": "apps.docker.tasks.refresh_catalog", "schedule": crontab(hour="*/6", minute=41)},
    "docker-nightly": {"task": "apps.docker.tasks.nightly", "schedule": crontab(hour=3, minute=27)},
    # Virtual machines: look after them every minute (crashes, freezes, moments and backups that are due); at night
    # the bin, and one new backup is started to prove it
    "vm-minute": {"task": "apps.vm.tasks.minute", "schedule": 60.0},
    "vm-nightly": {"task": "apps.vm.tasks.nightly", "schedule": crontab(hour=5, minute=23)},
    "panic-purge": {"task": "apps.panic.tasks.purge", "schedule": 600.0},
    "panic-tidy": {"task": "apps.panic.tasks.tidy", "schedule": 300.0},
    "panic-app-refresh": {"task": "apps.panic.tasks.app_refresh", "schedule": 86400.0},
    # Box health: sleeps, freezes and sudden stops the agent saw become alerts
    "monitor-health": {"task": "apps.monitoring.tasks.watch_health", "schedule": 60.0},
}
# A job that waited longer than its own interval is dropped (the next one is already queued): after a busy
# moment the workers catch up at once instead of working through a backlog of stale turns.
for _entry in app.conf.beat_schedule.values():
    if isinstance(_entry["schedule"], (int, float)):
        _entry.setdefault("options", {})["expires"] = max(15, int(_entry["schedule"]))
# how long a running turn keeps the next one out: three intervals (at least 2 minutes) — so a job that died with
# its worker (a restart, an update) holds nothing up for long; daily and hourly jobs: the hard time limit
SCHEDULED = {e["task"]: (max(120, 3 * int(e["schedule"])) if isinstance(e["schedule"], (int, float)) else 1800)
             for e in app.conf.beat_schedule.values()}


@worker_ready.connect
def _fresh_start(**kw):
    """A worker that starts again: turns left marked "running" by a worker that was stopped are free again."""
    try:
        from django.core.cache import cache
        cache.delete_many([f"celery:running:{t}" for t in SCHEDULED])
    except Exception:
        pass
