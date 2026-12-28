"""Knock-Knock on the box: each person connects their own account; files are linked to a Kura survey or a Hanns
presentation and follow it.

A link is one of
  data    answers of a survey (all, clean, or the result of a cleaning pipeline) as Excel. Comes from Kura only: the file
          is read-only here, for everybody, and there is no way back that could touch an answer.
  form    the questionnaire as Excel. Both ways: a save here is the next version in Kura.
  deck    a Hanns presentation as PowerPoint (or in Slides). Both ways.
  source  an Excel table of the box that feeds a cleaning pipeline in Kura. Goes to Kura only.
"""
from django.conf import settings
from django.db import models

from apps.core.models import BaseModel, SingletonModel

URL = "https://nokknock.app"


class KnockSettings(SingletonModel):
    enabled = models.BooleanField(default=True, verbose_name="People may connect Knock-Knock")
    url = models.CharField(max_length=200, default=URL, verbose_name="Address of Knock-Knock")

    class Meta:
        verbose_name = "Knock-Knock settings"


class KnockAccount(BaseModel):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    url = models.CharField(max_length=200)
    key_enc = models.TextField()
    name = models.CharField(max_length=150, blank=True)
    email = models.CharField(max_length=254, blank=True)
    error = models.CharField(max_length=300, blank=True)
    broken = models.BooleanField(default=False)                  # the key was taken back on Knock-Knock

    @property
    def key(self):
        from apps.devices.models import decrypt
        return decrypt(self.key_enc)


class KnockLink(BaseModel):
    KINDS = [("data", "Answers from Kura"), ("form", "Kura questionnaire"), ("deck", "Hanns presentation"), ("source", "Data for a Kura pipeline")]
    STATES = [("ok", "Up to date"), ("busy", "Working"), ("changed", "Not sent yet"), ("problem", "Has mistakes"), ("conflict", "Changed on both sides"), ("error", "Could not be reached"), ("gone", "No longer there")]
    file = models.OneToOneField("files.File", on_delete=models.CASCADE, related_name="knock")
    account = models.ForeignKey(KnockAccount, on_delete=models.CASCADE, related_name="links")
    kind = models.CharField(max_length=6, choices=KINDS)
    code = models.CharField(max_length=20)
    what = models.CharField(max_length=60, blank=True)            # data: raw, clean, pipeline:7 · source: the dataset
    title = models.CharField(max_length=200, blank=True)
    label = models.CharField(max_length=200, blank=True)          # “Cleaned by Main”
    state = models.CharField(max_length=8, choices=STATES, default="ok")
    note = models.CharField(max_length=400, blank=True)
    stamp = models.CharField(max_length=120, blank=True)          # how it was over there when both were the same
    seen = models.CharField(max_length=120, blank=True)           # how it is over there, as last heard
    sha = models.CharField(max_length=64, blank=True)             # how the file was here when both were the same
    version = models.PositiveIntegerField(default=0)              # Kura's version of the questionnaire
    draft = models.BooleanField(default=False)                    # form: only the draft, no new version
    auto = models.BooleanField(default=True)                      # send a new version of the file by itself
    news = models.JSONField(default=dict, blank=True)             # what the last refresh brought, or the mistakes found
    opened = models.DateTimeField(null=True, blank=True)
    checked = models.DateTimeField(null=True, blank=True)
    synced = models.DateTimeField(null=True, blank=True)

    @property
    def locked(self):
        return self.kind == "data"


class KnockPlayer(BaseModel):
    """The code Hanns draws slides with, as Knock-Knock gave it. Kept here, so presentations also open without internet."""
    sha = models.CharField(max_length=40, unique=True)
    url = models.CharField(max_length=200)
    data = models.JSONField(default=dict)                          # {css, js: [...], fonts, leaflet_css}
    libs = models.JSONField(default=dict)                          # {"Plotly": address, "L": address}
    code = models.JSONField(default=dict)                          # the same libraries, fetched
