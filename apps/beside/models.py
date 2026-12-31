"""Easy in every file: one talk for each person and file. Other people who may open the file do not see it."""
import json

from django.conf import settings
from django.db import models

from apps.core.models import BaseModel


class Talk(BaseModel):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    file = models.ForeignKey("files.File", on_delete=models.CASCADE, related_name="+", null=True, blank=True)
    plan = models.ForeignKey("office.Plan", on_delete=models.CASCADE, related_name="+", null=True, blank=True)       # a plan of the Planner instead

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "file"], name="beside_one_talk"), models.UniqueConstraint(fields=["user", "plan"], name="beside_one_plan_talk")]

    @property
    def thing(self):
        """The file this talk is about — or the plan, which behaves like one (hands/plan.py)."""
        if self.plan_id:
            from .hands.plan import PlanFile
            return PlanFile(self.plan, self.user)
        return self.file


class Turn(BaseModel):
    """A question and what came of it. The words are sealed like the files on an encrypted drive: they may repeat them."""
    STATUS = [("run", "Easy is at it"), ("done", "Done"), ("fail", "Did not work"), ("stop", "Stopped")]
    talk = models.ForeignKey(Talk, on_delete=models.CASCADE, related_name="turns")
    status = models.CharField(max_length=4, choices=STATUS, default="run")
    sealed = models.TextField(blank=True)
    where = models.CharField(max_length=8, blank=True)                 # box or cloud
    model = models.CharField(max_length=100, blank=True)
    tokens = models.PositiveIntegerField(default=0)
    sha = models.CharField(max_length=64, blank=True)                  # the file as it was when Easy read it
    before_no = models.PositiveIntegerField(null=True, blank=True)     # the versions around the change: for “take it back”
    after_no = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["created"]

    @property
    def body(self):
        """{"ask", "pick", "answer", "ops", "res", "track", "new", "steps", "error", "made", "with"}"""
        if not hasattr(self, "_body"):
            from apps.devices.models import decrypt
            try:
                self._body = json.loads(decrypt(self.sealed) or "{}")
            except ValueError:
                self._body = {}
        return self._body

    def keep(self, **more):
        from apps.devices.models import encrypt
        self.body.update(more)
        self.sealed = encrypt(json.dumps(self.body, ensure_ascii=False, separators=(",", ":")))
        self.save()
