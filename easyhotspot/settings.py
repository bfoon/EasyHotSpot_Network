"""EasyHotSpot settings. Everything comes from /etc/easyhotspot/ehs.env (see install.sh)."""
import os
from pathlib import Path
from urllib.parse import urlparse

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_env_file(path):
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env_file(os.environ.get("EHS_ENV_FILE", "/etc/easyhotspot/ehs.env"))
_load_env_file(BASE_DIR / ".env")


def env(key, default=None):
    return os.environ.get(key, default)


def env_bool(key, default=False):
    return str(env(key, "1" if default else "0")).lower() in ("1", "true", "yes", "on")


VERSION = "2.0.0"
SECRET_KEY = env("EHS_SECRET_KEY", "dev-insecure-key-change-me")
DEBUG = env_bool("EHS_DEBUG", False)
ALLOWED_HOSTS = env("EHS_ALLOWED_HOSTS", "*").split(",")
CSRF_TRUSTED_ORIGINS = [o for o in env("EHS_CSRF_ORIGINS", "").split(",") if o]

DATA_DIR = Path(env("EHS_DATA_DIR", str(BASE_DIR / "var")))
CONFIG_DIR = Path(env("EHS_CONFIG_DIR", str(BASE_DIR / "var" / "etc")))
AGENT_SOCKET = env("EHS_AGENT_SOCKET", "/run/easyhotspot/agent.sock")
DRY_RUN = env_bool("EHS_DRY_RUN", True)
CURRENCY = env("EHS_CURRENCY", "GMD")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "rest_framework",
    "rest_framework.authtoken",
    "apps.core",
    "apps.network",
    "apps.firewall",
    "apps.hotspot",
    "apps.billing",
    "apps.devices",
    "apps.monitoring",
    "apps.explore",
    "apps.backup",
    "apps.api",
    "apps.taptap",
    "apps.security",
    "apps.ai",
    "apps.lab",
    "apps.updates",
    "apps.healing",
    "apps.printing",
    "apps.link",
    "apps.outside",
    "apps.pocket",
    "apps.chat",
    "apps.meetings",
    "apps.mikrotik",
    "apps.team",
    "apps.proxy",
    "apps.talk",
    "apps.panic",
    "apps.cdn",
    "apps.easysign",
    "apps.office",
    "apps.business",
    "apps.help",
    "apps.analytics",
    "apps.files",
    "apps.fvouchers",
    "apps.shop",
    "apps.flows",
    "apps.social",
    "apps.cctv",
    "apps.iot",
    "apps.vault",
    "apps.forge",
    "apps.notices",
    "apps.codeintel",
    "apps.buddy",
    "apps.ide",
    "apps.agents",
    "apps.insight",
    "apps.fleet",
    "apps.beside",
    "apps.knock",
    "apps.docker",
    "apps.vm",
]

MIDDLEWARE = [
    "apps.outside.middleware.ArriveMiddleware",        # what came through TapTap: https, secure cookies
    "django.middleware.security.SecurityMiddleware",
    "apps.mikrotik.services.login_routes.LoginRouteMiddleware",   # http://login.wifi/ … → where the box sends it
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "apps.core.background.BackgroundActionMiddleware",  # slow forms go behind the page, then notify (inside
                                                       # MessageMiddleware: each job keeps its own messages)
    "apps.core.live.LiveMiddleware",               # live page refreshes get only the regions they ask for (inside
                                                   # MessageMiddleware, so it can drop flash messages nobody will see)
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.core.middleware.RealIPMiddleware",
    "apps.outside.middleware.RulesMiddleware",         # …and who may come in from there
    "apps.core.gate.GateMiddleware",                   # a new box: first its setup gate, then everything else
    "apps.core.middleware.RoleAccessMiddleware",
    "apps.core.middleware.ModuleGateMiddleware",
    "apps.files.suite.UsedMiddleware",                 # "Recently used" of the office apps
    "apps.core.errors.ErrorCaptureMiddleware",
]

ROOT_URLCONF = "easyhotspot.urls"
BACKGROUND_ACTIONS = env("EHS_BACKGROUND_ACTIONS", "1") not in ("0", "false", "no")
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.core.context_processors.appliance",
                "apps.help.context.help_button",
                "apps.buddy.context.friend",
                "apps.files.suite.context",
            ],
        },
    },
]
WSGI_APPLICATION = "easyhotspot.wsgi.application"


def _db_from_url(url):
    if not url:
        # timeout: a writer waits for another thread (gateway workers) instead of failing with "locked";
        # TEST NAME: a file, because the in-memory test database locks whole tables between threads
        return {"ENGINE": "django.db.backends.sqlite3", "NAME": str(DATA_DIR / "easyhotspot.sqlite3"),
                "OPTIONS": {"timeout": 20},
                "TEST": {"NAME": str(DATA_DIR / "test_easyhotspot.sqlite3")}}
    u = urlparse(url)
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": u.path.lstrip("/"),
        "USER": u.username,
        "PASSWORD": u.password,
        "HOST": u.hostname or "127.0.0.1",
        "PORT": u.port or 5432,
        "CONN_MAX_AGE": 60,
        "OPTIONS": {"connect_timeout": 10},     # a stuck PostgreSQL gives an error, not a command that never ends
    }


DATABASES = {"default": _db_from_url(env("EHS_DATABASE_URL"))}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
]

LANGUAGE_CODE = "en"
TIME_ZONE = env("EHS_TIME_ZONE", "Africa/Banjul")
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = Path(env("EHS_STATIC_ROOT", str(DATA_DIR / "static")))
MEDIA_URL = "/media/"
MEDIA_ROOT = Path(env("EHS_MEDIA_ROOT", str(DATA_DIR / "media")))

LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
SESSION_COOKIE_NAME = "ehs_session"
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_NAME = "ehs_csrf"

REDIS_URL = env("EHS_REDIS_URL", "")
CELERY_BROKER_URL = REDIS_URL or "memory://"
CELERY_RESULT_BACKEND = None
CELERY_TASK_ALWAYS_EAGER = not bool(REDIS_URL)
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_IGNORE_RESULT = True
# AI calls can take a minute: they run in their own worker (ehs-ai-worker) so accounting never waits
# The hotspot's own jobs (usage, time and data limits, expiry, payments) have their own lane and worker
# (ehs-worker-fast): a slow job elsewhere — a router that doesn't answer, a backup, a scan — never holds them up.
# the TapTap Link check-in is quick now (its replies run behind it): in the fast lane it is never late either
CELERY_FAST_TASKS = ("apps.taptap.tasks.taptap_heartbeat", "apps.hotspot.tasks.accounting_tick", "apps.hotspot.tasks.reconcile_kernel",
                     "apps.hotspot.tasks.expire_vouchers", "apps.billing.tasks.poll_pending_payments",
                     "apps.monitoring.tasks.watch_health",
                     "apps.docker.tasks.go_live",            # a push that is live in seconds
                     # an emergency must not wait behind a backup or a report
                     "apps.panic.tasks.deliver", "apps.panic.tasks.voice_to_talk", "apps.panic.tasks.relay_end")
CELERY_TASK_ROUTES = {"apps.ai.tasks.*": {"queue": "ai"}, "apps.insight.tasks.write": {"queue": "ai"}, "apps.buddy.tasks.think": {"queue": "ai"}, "apps.agents.tasks.work": {"queue": "ai"}, "apps.agents.tasks.plan": {"queue": "ai"}, "apps.beside.tasks.think": {"queue": "ai"}, "apps.beside.tasks.formula": {"queue": "ai"}, "apps.ide.tasks.build": {"queue": "ai"}, "apps.ide.tasks.quick": {"queue": "ai"}, "apps.explore.tasks.design": {"queue": "ai"}, "apps.explore.tasks.explain": {"queue": "ai"}, "apps.office.tasks.film_idea": {"queue": "ai"}, "apps.office.tasks.pen_work": {"queue": "ai"}, "apps.flows.tasks.draw": {"queue": "ai"}, "apps.flows.tasks.look": {"queue": "ai"}, "apps.chat.tasks.think": {"queue": "ai"}, **{f"apps.meetings.tasks.{t}": {"queue": "ai"} for t in ("write", "close", "think", "draft")}, **{t: {"queue": "fast"} for t in CELERY_FAST_TASKS}}
# a worker takes one job at a time (no job waits behind a slow one in a worker's private queue), no job runs
# for ever, and a worker process that grew too big is replaced
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_SOFT_TIME_LIMIT = 1500
CELERY_TASK_TIME_LIMIT = 1800
CELERY_WORKER_MAX_MEMORY_PER_CHILD = 400_000

if REDIS_URL:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL}}
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
                          "LOCATION": str(DATA_DIR / "cache")}}

# PostgreSQL: end sessions a daemon thread left open before the test database is dropped (see the runner)
TEST_RUNNER = "easyhotspot.test_runner.Runner"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "apps.link.auth.LinkTokenAuthentication",
        "rest_framework.authentication.TokenAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["apps.lab.permissions.Authenticated"],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 100,
}

# System › Email (apps/core/services/mail.py) decides; without an account there, EHS_EMAIL_BACKEND / EHS_EMAIL_HOST
EMAIL_BACKEND = "apps.core.services.mail.Backend"
EHS_EMAIL_FALLBACK = env("EHS_EMAIL_BACKEND", "")
EMAIL_HOST = env("EHS_EMAIL_HOST", "")
EMAIL_PORT = int(env("EHS_EMAIL_PORT", "587"))
EMAIL_HOST_USER = env("EHS_EMAIL_USER", "")
EMAIL_HOST_PASSWORD = env("EHS_EMAIL_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EHS_EMAIL_TLS", True)
DEFAULT_FROM_EMAIL = env("EHS_EMAIL_FROM", "EasyHotSpot <noreply@easyhotspot.local>")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": env("EHS_LOG_LEVEL", "INFO")},
}

for _d in (DATA_DIR, CONFIG_DIR, MEDIA_ROOT):
    try:
        _d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
