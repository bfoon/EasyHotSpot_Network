"""
Bring-your-own-LLM assistant: the admin plugs in their own provider + API key.
Conversations, tool calls, approval queue, scheduled missions and AI-built dashboards.
"""
from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel, SingletonModel

PROVIDERS = [
    ("openai", "OpenAI"),
    ("anthropic", "Anthropic (Claude)"),
    ("gemini", "Google Gemini (OpenAI-compatible endpoint)"),
    ("openrouter", "OpenRouter"),
    ("groq", "Groq"),
    ("mistral", "Mistral"),
    ("deepseek", "DeepSeek"),
    ("moonshot", "Kimi (Moonshot AI)"),
    ("qwen", "Qwen (Alibaba Cloud)"),
    ("zai", "GLM (Z.ai)"),
    ("minimax", "MiniMax"),
    ("siliconflow", "SiliconFlow (many open models)"),
    ("ollama", "Ollama / local model (no key)"),
    ("custom", "Other OpenAI-compatible API"),
]
BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "openrouter": "https://openrouter.ai/api/v1",
    "groq": "https://api.groq.com/openai/v1",
    "mistral": "https://api.mistral.ai/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "moonshot": "https://api.moonshot.ai/v1",
    "qwen": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
    "zai": "https://api.z.ai/api/paas/v4",
    "minimax": "https://api.minimax.io/v1",
    "siliconflow": "https://api.siliconflow.com/v1",
    "ollama": "http://127.0.0.1:11434/v1",
    "custom": "",
}


class AiSettings(SingletonModel):
    MODES = [("off", "Read-only — the AI can look and advise, never act"),
             ("approve", "Propose — every action waits for an admin to approve it (recommended)"),
             ("auto", "Autonomous for low-risk actions — blocks, kicks, alerts run at once; risky ones still need approval")]
    PRIVACY = [("full", "Send details (IPs, MACs, voucher codes, user names)"),
               ("masked", "Mask MAC addresses, voucher codes and user names before sending")]
    enabled = models.BooleanField(default=False)
    provider = models.CharField(max_length=12, choices=PROVIDERS, default="openai")
    base_url = models.CharField(max_length=200, blank=True, help_text="Leave empty for the provider's default")
    model = models.CharField(max_length=100, blank=True,
                             help_text="Model name from your provider, e.g. a GPT, Claude, Gemini or Llama model id")
    api_key_enc = models.TextField(blank=True, editable=False)
    assistant_name = models.CharField(max_length=40, default="Shield AI")
    temperature = models.FloatField(default=0.2)
    max_tokens = models.PositiveIntegerField(default=1800, help_text="Longest single answer")
    daily_token_budget = models.PositiveIntegerField(default=300000, help_text="0 = no limit")
    tokens_today = models.PositiveIntegerField(default=0, editable=False)
    budget_day = models.DateField(null=True, blank=True, editable=False)
    action_mode = models.CharField(max_length=8, choices=MODES, default="approve")
    privacy = models.CharField(max_length=8, choices=PRIVACY, default="full")
    extra_instructions = models.TextField(blank=True, help_text="House rules for the AI (language, tone, who to call…)")
    last_test_at = models.DateTimeField(null=True, blank=True, editable=False)
    last_error = models.TextField(blank=True, editable=False)
    # the box's own AI (apps/ai/local.py): Ollama on 127.0.0.1, sealed from the internet
    local_chat_model = models.CharField(max_length=100, blank=True, verbose_name="Local model for answers and documents")
    local_embed_model = models.CharField(max_length=100, blank=True, verbose_name="Local model for the search index")
    local_quick_model = models.CharField(max_length=100, blank=True, verbose_name="A smaller local model for short things")
    local_only = models.BooleanField(default=False, verbose_name="Keep everything in the box",
                                     help_text="Every AI feature uses only the box's own model: nothing is sent to a "
                                               "cloud provider, not even by the assistant or the missions.")
    allow_cloud_docs = models.BooleanField(default=False, verbose_name="Let the cloud provider read box documents",
                                           help_text="Without a local model, 'Ask your box' and the document assistant "
                                                     "send the texts they need to your provider. Off: they wait for "
                                                     "the local model.")
    # which way questions go (apps/ai/way.py). "": nobody has chosen; the order of the AI team decides, and documents ask the box first
    WAYS = [("outside", "An outside AI first, the box helps"), ("box", "The box first, an outside AI helps"), ("only", "Only the box")]
    first = models.CharField(max_length=8, blank=True, choices=WAYS[:2])            # (only the box: local_only)
    docs_first = models.CharField(max_length=8, blank=True, choices=WAYS)
    patience = models.PositiveIntegerField(default=120)                             # seconds the box may take when it goes first; 0: as long as it likes
    index_files = models.BooleanField(default=True, verbose_name="Index the file server (documents, sheets, PDFs…)")
    index_planner = models.BooleanField(default=True, verbose_name="Index the planner and forms")
    index_max_mb = models.PositiveIntegerField(default=20, verbose_name="Largest file to read (MB)")
    index_encrypted = models.BooleanField(default=False, verbose_name="Also index drives that are encrypted",
                                          help_text="Their text is kept sealed in the index, like the files themselves.")

    class Meta:
        verbose_name = "AI settings"

    def __str__(self):
        return "AI settings"

    @property
    def endpoint(self):
        return (self.base_url or BASE_URLS.get(self.provider, "")).rstrip("/")

    def set_key(self, key):
        from apps.devices.models import encrypt
        self.api_key_enc = encrypt(key.strip()) if key else ""

    def get_key(self):
        from apps.devices.models import decrypt
        return decrypt(self.api_key_enc) if self.api_key_enc else ""

    @property
    def has_key(self):
        return bool(self.api_key_enc)

    @property
    def ready(self):
        if self.local_only:
            return self.enabled and bool(self.local_chat_model)
        if self.first == "box" and self.local_chat_model:
            return self.enabled
        return self.enabled and bool(self.model) and (self.has_key or self.provider in ("ollama", "custom"))

    @property
    def is_local(self):
        """The assistant's own provider is the box's engine (or must be)."""
        return self.local_only or (self.first == "box" and bool(self.local_chat_model)) or (self.provider == "ollama" and self.endpoint.startswith(("http://127.0.0.1", "http://localhost")))

    def charge(self, tokens):
        today = timezone.localdate()
        if self.budget_day != today:
            AiSettings.objects.filter(pk=self.pk).update(budget_day=today, tokens_today=0)
            self.budget_day, self.tokens_today = today, 0
        AiSettings.objects.filter(pk=self.pk).update(tokens_today=models.F("tokens_today") + int(tokens))
        self.tokens_today += int(tokens)

    def over_budget(self):
        if not self.daily_token_budget:
            return False
        return self.budget_day == timezone.localdate() and self.tokens_today >= self.daily_token_budget


class Member(BaseModel):
    """One model of the AI team (apps/ai/team.py). When one stops, the next goes on. The first that is on is also kept
    in AiSettings (provider, model, key), which the rest of the box reads."""
    JOBS = [("chat", "Questions"), ("code", "Writing code"), ("typing", "Suggestions while typing"), ("docs", "Documents"), ("eyes", "Pictures")]
    name = models.CharField(max_length=40)
    provider = models.CharField(max_length=12, choices=PROVIDERS)
    base_url = models.CharField(max_length=200, blank=True)
    model = models.CharField(max_length=100)
    api_key_enc = models.TextField(blank=True, editable=False)
    order = models.PositiveSmallIntegerField(default=0)
    on = models.BooleanField(default=True)
    good = models.JSONField(default=list, blank=True)            # jobs it does first
    fur = models.CharField(max_length=8, default="mint")
    shape = models.CharField(max_length=8, default="fluffy")
    wear = models.CharField(max_length=8, default="none")
    day_limit = models.PositiveIntegerField(default=0)           # tokens a day; 0: as many as the box's budget
    price_in = models.FloatField(default=0)                      # US dollars for a million tokens
    price_out = models.FloatField(default=0)
    rest_until = models.DateTimeField(null=True, blank=True)
    rest_why = models.CharField(max_length=300, blank=True)
    fails = models.PositiveSmallIntegerField(default=0)          # in a row
    last_ok = models.DateTimeField(null=True, blank=True)
    speed = models.PositiveIntegerField(default=0)               # ms for an answer, on average
    day = models.DateField(null=True, blank=True)
    tokens_today = models.PositiveIntegerField(default=0)
    answers_today = models.PositiveIntegerField(default=0)
    cost_today = models.FloatField(default=0)
    cost_all = models.FloatField(default=0)

    class Meta:
        ordering = ["order", "created"]

    def __str__(self):
        return self.name

    endpoint = AiSettings.endpoint
    set_key = AiSettings.set_key
    get_key = AiSettings.get_key


class Talk(models.Model):
    """What the members of the team say to each other about the work (apps/ai/huddle.py)."""
    id = models.BigAutoField(primary_key=True)
    created = models.DateTimeField(auto_now_add=True)
    room = models.CharField(max_length=40, default="team", db_index=True)      # "team", the number of a question, or of a job of the agents
    src = models.CharField(max_length=40, blank=True)                          # members
    dst = models.CharField(max_length=40, blank=True)
    name = models.CharField(max_length=60)
    to_name = models.CharField(max_length=60, blank=True)
    n = models.PositiveSmallIntegerField(default=0)                            # helpers of a job
    to = models.PositiveSmallIntegerField(default=0)
    kind = models.CharField(max_length=8, default="say")                       # say deal hand take help
    text = models.CharField(max_length=300)

    class Meta:
        ordering = ["id"]


class Conversation(BaseModel):
    KINDS = [("chat", "Chat"), ("mission", "Mission run"), ("incident", "Incident analysis"), ("dashboard", "Dashboard")]
    title = models.CharField(max_length=160, default="New conversation")
    kind = models.CharField(max_length=10, choices=KINDS, default="chat")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    busy = models.BooleanField(default=False)
    error = models.TextField(blank=True)
    tokens = models.PositiveIntegerField(default=0)
    who = models.CharField(max_length=40, blank=True)            # a member of the AI team that should answer first

    class Meta:
        ordering = ["-updated"]

    def __str__(self):
        return self.title


class Message(BaseModel):
    ROLES = [("user", "User"), ("assistant", "Assistant"), ("tool", "Tool"), ("note", "Note")]
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="messages")
    role = models.CharField(max_length=10, choices=ROLES)
    content = models.TextField(blank=True)
    tool_calls = models.JSONField(default=list, blank=True)
    tool_call_id = models.CharField(max_length=80, blank=True)
    tool_name = models.CharField(max_length=60, blank=True)
    tokens = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["created"]


class ActionProposal(BaseModel):
    STATUS = [("pending", "Waiting for approval"), ("approved", "Approved"), ("rejected", "Rejected"),
              ("executed", "Done"), ("failed", "Failed")]
    conversation = models.ForeignKey(Conversation, null=True, blank=True, on_delete=models.SET_NULL)
    mission_run = models.ForeignKey("MissionRun", null=True, blank=True, on_delete=models.SET_NULL)
    tool = models.CharField(max_length=60)
    args = models.JSONField(default=dict)
    summary = models.CharField(max_length=300)
    reason = models.TextField(blank=True, help_text="Why the AI wants to do this")
    risk = models.CharField(max_length=6, default="high")
    status = models.CharField(max_length=10, choices=STATUS, default="pending", db_index=True)
    result = models.TextField(blank=True)
    decided_by = models.CharField(max_length=60, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return self.summary


class Mission(BaseModel):
    SCHEDULES = [("interval", "Every N minutes"), ("daily", "Every day at"), ("weekly", "Every week on"),
                 ("manual", "Only when I press Run")]
    NOTIFY = [("app", "Only here (mission page + alerts list)"),
              ("findings", "Alert channels when something needs attention"),
              ("always", "Alert channels after every run")]
    WEEKDAYS = [(0, "Monday"), (1, "Tuesday"), (2, "Wednesday"), (3, "Thursday"), (4, "Friday"), (5, "Saturday"),
                (6, "Sunday")]
    name = models.CharField(max_length=100)
    goal = models.TextField(help_text="What the AI agent should do, in plain words")
    schedule = models.CharField(max_length=8, choices=SCHEDULES, default="daily")
    interval_minutes = models.PositiveIntegerField(default=60)
    at_time = models.TimeField(default="07:30")
    weekday = models.PositiveSmallIntegerField(choices=WEEKDAYS, default=0)
    may_act = models.BooleanField(default=True, help_text="Allowed to take actions (within the AI action policy)")
    notify = models.CharField(max_length=10, choices=NOTIFY, default="findings")
    enabled = models.BooleanField(default=True)
    last_run_at = models.DateTimeField(null=True, blank=True, editable=False)
    next_run_at = models.DateTimeField(null=True, blank=True, editable=False)
    last_status = models.CharField(max_length=10, blank=True, editable=False)
    last_headline = models.CharField(max_length=300, blank=True, editable=False)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def compute_next(self, after=None):
        import datetime
        after = timezone.localtime(after or timezone.now())
        if self.schedule == "manual":
            return None
        if self.schedule == "interval":
            return after + datetime.timedelta(minutes=max(5, self.interval_minutes))
        t = self.at_time if not isinstance(self.at_time, str) else datetime.time.fromisoformat(self.at_time)
        cand = after.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
        if self.schedule == "daily":
            return cand if cand > after else cand + datetime.timedelta(days=1)
        days = (self.weekday - cand.weekday()) % 7
        cand = cand + datetime.timedelta(days=days)
        return cand if cand > after else cand + datetime.timedelta(days=7)


class MissionRun(BaseModel):
    mission = models.ForeignKey(Mission, on_delete=models.CASCADE, related_name="runs")
    conversation = models.ForeignKey(Conversation, null=True, blank=True, on_delete=models.SET_NULL)
    status = models.CharField(max_length=10, default="running")       # running ok attention critical error
    headline = models.CharField(max_length=300, blank=True)
    report = models.TextField(blank=True)
    actions = models.JSONField(default=list, blank=True)
    tokens = models.PositiveIntegerField(default=0)
    finished_at = models.DateTimeField(null=True, blank=True)
    triggered_by = models.CharField(max_length=40, default="schedule")

    class Meta:
        ordering = ["-created"]


class AiDashboard(BaseModel):
    title = models.CharField(max_length=120)
    prompt = models.TextField(blank=True)
    spec = models.JSONField(default=dict)
    created_by = models.CharField(max_length=60, default="ai")
    pinned = models.BooleanField(default=False, help_text="Show a link on the Shield overview")

    class Meta:
        ordering = ["-pinned", "-updated"]

    def __str__(self):
        return self.title


# ------------------------------------------------------------------ the box's knowledge (apps/ai/knowledge.py)
class KnowledgeDoc(BaseModel):
    """One thing the box can read: a file, a planner board, the box's facts, a manual page."""
    SOURCES = [("files", "File server"), ("planner", "Planner"), ("forms", "Forms"), ("facts", "Box facts"), ("meetings", "Meetings"),
               ("manual", "Manual")]
    source = models.CharField(max_length=10, choices=SOURCES, db_index=True)
    ref = models.CharField(max_length=80, help_text="The thing's id in its own app")
    title = models.CharField(max_length=200)
    url = models.CharField(max_length=300, blank=True)
    sha = models.CharField(max_length=64, blank=True, help_text="What was read (re-read only when it changes)")
    size = models.PositiveIntegerField(default=0, help_text="Characters of text")
    chunks = models.PositiveIntegerField(default=0)
    sealed = models.BooleanField(default=False, help_text="Its text is encrypted in the index")
    embed_model = models.CharField(max_length=100, blank=True)
    indexed_at = models.DateTimeField(null=True, blank=True)
    error = models.CharField(max_length=200, blank=True)

    class Meta:
        unique_together = [("source", "ref")]
        ordering = ["source", "title"]

    def __str__(self):
        return self.title


class KnowledgeChunk(models.Model):
    id = models.BigAutoField(primary_key=True)
    doc = models.ForeignKey(KnowledgeDoc, on_delete=models.CASCADE, related_name="parts")
    n = models.PositiveIntegerField()
    text = models.TextField()
    words = models.TextField(blank=True, help_text="Lower-case words, for the keyword search")
    vec = models.BinaryField(null=True, blank=True, help_text="float32 vector of the embedding model")

    class Meta:
        ordering = ["doc", "n"]


class AiJob(BaseModel):
    """A question for the box or a document task, done by the AI worker; the page shows it as it is written."""
    KINDS = [("ask", "Ask your box"), ("doc", "Document task"), ("draft", "New document")]
    STATES = [("queued", "Waiting"), ("running", "Writing"), ("done", "Done"), ("failed", "Failed")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.CASCADE, related_name="ai_jobs")
    kind = models.CharField(max_length=6, choices=KINDS)
    task = models.CharField(max_length=20, blank=True)
    title = models.CharField(max_length=200)
    params = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=8, choices=STATES, default="queued")
    result = models.TextField(blank=True)
    sources = models.JSONField(default=list, blank=True)
    model = models.CharField(max_length=100, blank=True)
    where = models.CharField(max_length=10, default="box", help_text="box (local) or the cloud provider")
    tokens = models.PositiveIntegerField(default=0)
    error = models.CharField(max_length=300, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    saved_file = models.CharField(max_length=40, blank=True, help_text="The document it was saved as")

    class Meta:
        ordering = ["-created"]


# ------------------------------------------------------------------ what the owner teaches it (AI › Skills & tools)
class AiSkill(BaseModel):
    """A way of working, written once: the AI reads it when the question fits, or when someone types /its-name."""
    slug = models.SlugField(max_length=40, unique=True)
    title = models.CharField(max_length=80)
    when = models.CharField(max_length=240, help_text="One sentence: when the AI should use it")
    instructions = models.TextField(help_text="The steps, in plain words (Markdown)")
    tools = models.JSONField(default=list, blank=True, help_text="Tools it needs")
    enabled = models.BooleanField(default=True)
    uses = models.PositiveIntegerField(default=0)
    created_by = models.CharField(max_length=60, blank=True)

    class Meta:
        ordering = ["slug"]

    def __str__(self):
        return self.title


class AiTool(BaseModel):
    """An API the AI may call: one address, its parameters, a sealed key. The host never comes from the AI."""
    slug = models.CharField(max_length=40, unique=True)
    description = models.CharField(max_length=400)
    method = models.CharField(max_length=6, default="GET")
    url = models.CharField(max_length=500, help_text="https://api.example.com/orders/{id}?day={day} — or app:shop/api/orders")
    params = models.JSONField(default=list, blank=True)          # [{"name", "type", "about", "required"}]
    body = models.TextField(blank=True, help_text="JSON body with {name} where a value goes; empty: the parameters left")
    headers_enc = models.TextField(blank=True)
    acts = models.BooleanField(default=False, help_text="It changes something: waits for approval")
    enabled = models.BooleanField(default=True)
    calls = models.PositiveIntegerField(default=0)
    last_error = models.CharField(max_length=200, blank=True)
    created_by = models.CharField(max_length=60, blank=True)

    class Meta:
        ordering = ["slug"]

    def __str__(self):
        return self.slug
