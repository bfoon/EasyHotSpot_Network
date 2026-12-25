"""Docker apps & build tools: the engine's settings, the web apps (compose projects the box writes), their deploys
(every image kept for one-click roll back), the tool packs pipelines build in, and the Windows PCs that build what
Linux can't."""
import ipaddress

from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models

from apps.core.models import BaseModel, SingletonModel

APP_NAME = RegexValidator(r"^[a-z][a-z0-9-]{1,30}$", "2–31 small letters, digits or dashes, starting with a letter")


class DockerSettings(SingletonModel):
    installed = models.BooleanField(default=False)
    version = models.CharField(max_length=40, blank=True)
    source = models.CharField(max_length=12, default="docker", choices=[("docker", "Docker's own packages"),
                                                                        ("distribution", "The distribution's packages")])
    pool = models.CharField(max_length=18, blank=True, help_text="Addresses Docker gives its networks (never the box's)")
    data_root = models.CharField(max_length=120, blank=True, help_text="Empty: /var/lib/docker")
    mirror = models.CharField(max_length=120, blank=True, help_text="A registry mirror (https://…), optional")
    build_memory_mb = models.PositiveIntegerField(default=4096, help_text="Memory a build step may use")
    build_cpu_percent = models.PositiveIntegerField(default=200, help_text="CPU a build step may use (100 = one core)")
    auto_update_tools = models.BooleanField(default=False, help_text="Download newer builds of the tools every Sunday night")
    auto_clean = models.BooleanField(default=True, help_text="Every night: old build containers, unused layers, old build cache")
    catalog = models.JSONField(default=dict, blank=True)
    catalog_at = models.DateTimeField(null=True, blank=True)
    catalog_note = models.CharField(max_length=200, blank=True)
    last_error = models.CharField(max_length=300, blank=True)

    def __str__(self):
        return "Docker settings"


class ToolPack(BaseModel):
    """A tool image pipelines build in (Flutter, Android SDK, .NET, Electron + Wine, Go …). Updated on its own: a
    newer build is downloaded from its registry, never with the box's updates."""
    STATUS = [("none", "Not on the box"), ("installing", "Downloading"), ("ready", "Ready"), ("updating", "Updating"),
              ("failed", "Failed"), ("removing", "Removing")]
    key = models.SlugField(max_length=30, unique=True)
    image = models.CharField(max_length=200)                    # with its tag: ghcr.io/cirruslabs/flutter:stable
    status = models.CharField(max_length=12, default="none", choices=STATUS)
    image_id = models.CharField(max_length=80, blank=True)
    bytes = models.BigIntegerField(default=0)
    installed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(null=True, blank=True)
    checked_at = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=300, blank=True)
    builds = models.PositiveIntegerField(default=0)
    last_used = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["key"]

    def __str__(self):
        return self.key

    @property
    def tag(self):
        return self.image.rsplit(":", 1)[1] if ":" in self.image.rsplit("/", 1)[-1] else "latest"


class WebApp(BaseModel):
    STATUS = [("new", "New"), ("starting", "Starting"), ("running", "Running"), ("stopped", "Stopped"),
              ("deploying", "Deploying"), ("failed", "Failed")]
    name = models.CharField(max_length=31, unique=True, validators=[APP_NAME])
    title = models.CharField(max_length=80)
    template = models.CharField(max_length=30, default="image")
    icon = models.CharField(max_length=40, default="bi-box-seam")
    spec = models.JSONField(default=dict)                       # {"services": {part: {...}}} (settings with secrets)
    main = models.CharField(max_length=31, default="web")       # the part that answers the web
    port = models.PositiveIntegerField(default=80)               # its port inside the container
    host_port = models.PositiveIntegerField(unique=True)         # 127.0.0.1:<host_port> on the box (20000–29999)
    internet = models.BooleanField(default=False, help_text="Also answer on the internet, on its own port")
    public_port = models.PositiveIntegerField(null=True, blank=True, unique=True)
    public_from = models.TextField(blank=True, help_text="Only these addresses on the internet (one per line); empty: anyone")
    upload_mb = models.PositiveIntegerField(default=64)
    memory_mb = models.PositiveIntegerField(default=0, help_text="0: no limit")
    cpus = models.FloatField(default=0, help_text="0: no limit")
    repo = models.ForeignKey("forge.Repo", null=True, blank=True, on_delete=models.SET_NULL, related_name="web_apps")
    branch = models.CharField(max_length=100, default="main")
    dockerfile = models.CharField(max_length=200, default="Dockerfile")
    # the box's own Dockerfile for a project that has none (from GitHub, say): used only while the commit lacks one,
    # never committed — so the project there stays as it is
    box_dockerfile = models.TextField(blank=True)
    stack = models.CharField(max_length=60, blank=True)          # what the box saw: "Node.js (Vite, built)", …
    auto_deploy = models.BooleanField(default=True, help_text="Deploy every push to the branch")
    image_tag = models.CharField(max_length=120, blank=True)    # the image of a repo app that runs now
    status = models.CharField(max_length=12, default="new", choices=STATUS)
    health = models.CharField(max_length=8, blank=True)         # ok | down | ""
    health_at = models.DateTimeField(null=True, blank=True)
    health_ms = models.PositiveIntegerField(default=0)
    last_error = models.CharField(max_length=400, blank=True)
    created_by = models.CharField(max_length=150, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.title or self.name

    def public_from_list(self):
        out = []
        for line in (self.public_from or "").replace(",", "\n").splitlines():
            try:
                out.append(str(ipaddress.ip_network(line.strip(), strict=False)))
            except ValueError:
                continue
        return [x for x in out if ":" not in x]

    def host(self, domain):
        return f"{self.name}.apps.{domain}"


class AppDeploy(BaseModel):
    """One version of an app: what it ran, from which commit and pipeline. The images stay for roll back."""
    STATUS = [("live", "Live"), ("old", "Earlier"), ("failed", "Failed"), ("rolled_back", "Rolled back")]
    app = models.ForeignKey(WebApp, on_delete=models.CASCADE, related_name="deploys")
    image = models.CharField(max_length=200)
    sha = models.CharField(max_length=40, blank=True)
    ref = models.CharField(max_length=200, blank=True)
    message = models.CharField(max_length=200, blank=True)
    pipeline = models.ForeignKey("forge.Pipeline", null=True, blank=True, on_delete=models.SET_NULL, related_name="app_deploys")
    by = models.CharField(max_length=150, blank=True)
    status = models.CharField(max_length=12, default="live", choices=STATUS)
    note = models.CharField(max_length=300, blank=True)
    seconds = models.FloatField(default=0)

    class Meta:
        ordering = ["-created"]


class BuildHelper(BaseModel):
    """A Windows PC that builds what Linux can't (Flutter for Windows, Visual Studio): it runs a small PowerShell
    helper that asks the box for steps, and sends back the log and the files."""
    name = models.CharField(max_length=60, unique=True)
    token_hash = models.CharField(max_length=64, db_index=True)
    enabled = models.BooleanField(default=True)
    os = models.CharField(max_length=120, blank=True)
    tools = models.JSONField(default=dict, blank=True)          # {"flutter": "3.27.1", "dotnet": "8.0.404", …}
    cpus = models.PositiveIntegerField(default=0)
    memory_mb = models.PositiveIntegerField(default=0)
    version = models.CharField(max_length=20, blank=True)
    last_seen = models.DateTimeField(null=True, blank=True)
    last_ip = models.CharField(max_length=45, blank=True)
    builds = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class HelperJob(BaseModel):
    STATUS = [("queued", "Waiting for a PC"), ("running", "Running"), ("success", "Passed"), ("failed", "Failed"),
              ("canceled", "Canceled")]
    pjob = models.OneToOneField("forge.PJob", on_delete=models.CASCADE, related_name="helper_job")
    helper = models.ForeignKey(BuildHelper, null=True, blank=True, on_delete=models.SET_NULL, related_name="jobs")
    status = models.CharField(max_length=10, default="queued", choices=STATUS)
    needs = models.JSONField(default=list, blank=True)          # tools the step asks for: ["flutter"]
    started = models.DateTimeField(null=True, blank=True)
    finished = models.DateTimeField(null=True, blank=True)
    exit_code = models.IntegerField(null=True, blank=True)

    def source_path(self):
        from pathlib import Path
        return Path(settings.DATA_DIR) / "docker" / "helper" / f"{self.pk}.zip"
