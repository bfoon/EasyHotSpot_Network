"""
Tiny CRUD engine: class-based views, manual POST handling (no Django forms),
model.full_clean() for validation.  Each resource is a `Crud` subclass and
`Crud.urls()` gives list / add / edit / delete routes.
"""
import datetime
import decimal

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import models
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views import View

from .models import audit


class Col:
    def __init__(self, name, label=None, fmt=None, badge=None, mono=False, money=False):
        self.name, self.label, self.fmt, self.badge, self.mono, self.money = name, label, fmt, badge, mono, money


def _get_attr(obj, name):
    for part in name.split("__"):
        obj = getattr(obj, part, None)
        if callable(obj):
            obj = obj()
        if obj is None:
            return None
    return obj


def parse_field(field, raw, files=None):
    if isinstance(field, models.BooleanField):
        return raw in ("on", "1", "true", "yes")
    if isinstance(field, (models.FileField,)):
        return files.get(field.name) if files else None
    if raw is None:
        return None
    raw = raw.strip()
    if isinstance(field, models.ForeignKey):
        if not raw:
            return None
        return field.related_model.objects.filter(pk=raw).first()
    if raw == "" and (field.null or isinstance(field, (models.IntegerField, models.DecimalField, models.FloatField,
                                                       models.DateTimeField, models.GenericIPAddressField,
                                                       models.TimeField))):
        return None if field.null else field.get_default()
    if isinstance(field, (models.IntegerField, models.PositiveIntegerField)):
        try:
            return int(raw)
        except ValueError:
            raise ValidationError({field.name: "Enter a whole number"})
    if isinstance(field, models.DecimalField):
        try:
            return decimal.Decimal(raw)
        except decimal.InvalidOperation:
            raise ValidationError({field.name: "Enter a number"})
    if isinstance(field, models.FloatField):
        return float(raw)
    if isinstance(field, models.DateTimeField):
        dt = parse_datetime(raw)
        if dt and timezone.is_naive(dt):
            dt = timezone.make_aware(dt)
        return dt
    if isinstance(field, models.TimeField):
        return datetime.time.fromisoformat(raw) if raw else None
    return raw


def widget_for(field):
    if field.choices:
        return "select"
    if isinstance(field, models.BooleanField):
        return "checkbox"
    if isinstance(field, models.ForeignKey):
        return "fk"
    if isinstance(field, models.TextField):
        return "textarea"
    if isinstance(field, (models.IntegerField, models.DecimalField, models.FloatField)):
        return "number"
    if isinstance(field, models.DateTimeField):
        return "datetime"
    if isinstance(field, models.TimeField):
        return "time"
    if isinstance(field, models.FileField):
        return "file"
    if "password" in field.name or "secret" in field.name or field.name.endswith("_key"):
        return "password"
    return "text"


class Crud:
    do_not_call_in_templates = True
    model = None
    slug = ""          # url prefix inside the app, e.g. "plans"
    title = ""
    icon = "bi-list"
    fields = []        # editable fields (names)
    columns = []       # list of Col or names
    search = []
    order = None
    help = ""
    sections = None    # optional [(title, [fields])]
    readonly_after_create = []
    can_add = True
    can_delete = True
    actions = []       # [(label, url-suffix, icon)]
    list_template = "crud/list.html"
    form_template = "crud/form.html"
    per_page = 50
    live = 30          # the list rows stay live (static/js/ehs-live.js): at once when the app's data changes, and at
                       # least every `live` seconds; 0 = a static list

    # hooks -------------------------------------------------------------
    @classmethod
    def queryset(cls, request):
        qs = cls.model.objects.all()
        return qs.order_by(*cls.order) if cls.order else qs

    @classmethod
    def before_save(cls, request, obj, created):
        pass

    @classmethod
    def after_save(cls, request, obj, created):
        pass

    @classmethod
    def pick(cls, request, obj, name):
        """A dropdown for a free-text field: [{"value", "label", "disabled", "group"}], or None for the usual widget.
        A field with a pick list also offers "Type a name…", so a value the box can't list stays possible."""
        return None

    @classmethod
    def field_choices(cls, field):
        if isinstance(field, models.ForeignKey):
            return [(str(o.pk), str(o)) for o in field.related_model.objects.all()[:500]]
        return [(str(k), v) for k, v in field.choices]

    @classmethod
    def base_url(cls):
        return f"/{cls.model._meta.app_label}/{cls.slug}/"

    @classmethod
    def urls(cls):
        name = f"{cls.model._meta.app_label}-{cls.slug}"
        return [
            path(f"{cls.slug}/", CrudList.as_view(crud=cls), name=f"{name}-list"),
            path(f"{cls.slug}/add/", CrudForm.as_view(crud=cls), name=f"{name}-add"),
            path(f"{cls.slug}/<uuid:pk>/", CrudForm.as_view(crud=cls), name=f"{name}-edit"),
            path(f"{cls.slug}/<uuid:pk>/delete/", CrudDelete.as_view(crud=cls), name=f"{name}-delete"),
            # "…/<id>/edit/" is what people (and old links) type: send it to the edit page, never "Not Found"
            path(f"{cls.slug}/<uuid:pk>/edit/", _to_edit, name=f"{name}-edit-alias"),
        ]


def _to_edit(request, pk):
    qs = request.META.get("QUERY_STRING", "")
    return redirect(request.path[:-len("edit/")] + (f"?{qs}" if qs else ""))


class CrudMixin(View):
    crud = None

    def ctx(self, **kw):
        c = self.crud
        if "obj" in kw:
            kw["is_new"] = kw["obj"]._state.adding
        extra = getattr(c, "extra_context", None)
        if extra is not None:
            kw.update(extra(getattr(self, "request", None), kw.get("obj")) or {})
        return {"crud": c, "title": c.title or c.model._meta.verbose_name_plural.title(), "icon": c.icon,
                "base_url": c.base_url(), "verbose_name": c.model._meta.verbose_name,
                "live_topic": c.model._meta.app_label, **kw}


class CrudList(CrudMixin):
    def get(self, request):
        c = self.crud
        qs = c.queryset(request)
        if not qs.ordered:
            qs = qs.order_by("created")
        q = request.GET.get("q", "").strip()
        if q and c.search:
            cond = Q()
            for f in c.search:
                cond |= Q(**{f"{f}__icontains": q})
            qs = qs.filter(cond)
        page = Paginator(qs, c.per_page).get_page(request.GET.get("page"))
        cols = [col if isinstance(col, Col) else Col(col) for col in (c.columns or c.fields[:5])]
        for col in cols:
            if not col.label:
                try:
                    col.label = c.model._meta.get_field(col.name.split("__")[0]).verbose_name.title()
                except Exception:
                    col.label = col.name.replace("_", " ").title()
        rows = []
        for obj in page.object_list:
            cells = []
            for col in cols:
                v = _get_attr(obj, col.name)
                display = getattr(obj, f"get_{col.name}_display", None)
                if display and "__" not in col.name:
                    v = display()
                if col.fmt:
                    v = col.fmt(v, obj)
                cells.append({"value": v, "col": col})
            rows.append({"obj": obj, "cells": cells})
        extra = {}
        if hasattr(c.model, "KINDS"):
            extra["kinds"] = c.model.KINDS
        return render(request, c.list_template, self.ctx(page=page, rows=rows, cols=cols, q=q, **extra))


class CrudForm(CrudMixin):
    def get_object(self, pk):
        return get_object_or_404(self.crud.queryset(self.request), pk=pk) if pk else self.crud.model()

    def build_fields(self, obj, errors=None, posted=None):
        c, out = self.crud, []
        for name in c.fields:
            f = c.model._meta.get_field(name)
            w = widget_for(f)
            if posted is not None and name in posted:
                val = posted.get(name)
            elif obj._state.adding and getattr(self, "request", None) is not None and name in self.request.GET \
                    and w not in ("password", "file"):
                val = self.request.GET.get(name)        # prefill from links like ?sid=123&ip=1.2.3.4
            else:
                val = getattr(obj, f.attname if isinstance(f, models.ForeignKey) else name, None)
                if w == "password" and val:
                    val = ""
                if w == "datetime" and val:
                    val = timezone.localtime(val).strftime("%Y-%m-%dT%H:%M")
            picks = c.pick(getattr(self, "request", None), obj, name) if w == "text" else None
            if picks is not None:
                w = "pick"
                cur = "" if val is None else str(val)
                if cur and not any(p["value"] == cur for p in picks):
                    picks = [{"value": cur, "label": f"{cur} (not found on the box right now)", "disabled": False,
                              "group": ""}] + picks
            out.append({
                "name": name, "label": f.verbose_name.capitalize(), "widget": w, "value": "" if val is None else val,
                "picks": picks,
                "help": f.help_text, "required": not f.blank and w not in ("checkbox",),
                "choices": c.field_choices(f) if w in ("select", "fk") else None,
                "error": (errors or {}).get(name),
                "readonly": obj.pk and not obj._state.adding and name in c.readonly_after_create,
                "is_secret": w == "password" and bool(getattr(obj, name, "")),
            })
        if c.sections:
            by = {f["name"]: f for f in out}
            return [{"title": t, "fields": [by[n] for n in names if n in by]} for t, names in c.sections]
        return [{"title": None, "fields": out}]

    def get(self, request, pk=None):
        obj = self.get_object(pk)
        return render(request, self.crud.form_template, self.ctx(obj=obj, sections=self.build_fields(obj)))

    def post(self, request, pk=None):
        c = self.crud
        obj = self.get_object(pk)
        created = obj._state.adding
        errors = {}
        for name in c.fields:
            if not created and name in c.readonly_after_create:
                continue
            f = c.model._meta.get_field(name)
            w = widget_for(f)
            raw = request.POST.get(name)
            if w == "password" and not raw and not created:
                continue  # keep existing secret
            if w == "file" and not request.FILES.get(name):
                continue
            if raw is None and w != "checkbox" and not f.null and f.has_default():
                continue  # not sent at all (an older form, a script): keep the value it has (a new row: its default)
            try:
                setattr(obj, name, parse_field(f, raw, request.FILES))
            except ValidationError as e:
                errors.update({k: v[0] if isinstance(v, list) else v for k, v in e.message_dict.items()})
        if not errors:
            try:
                c.before_save(request, obj, created)
                obj.full_clean()
            except ValidationError as e:
                errors = {k: "; ".join(v) for k, v in e.message_dict.items()}
        if errors:
            general = errors.pop("__all__", None)
            if general:
                messages.error(request, general)
            return render(request, c.form_template,
                          self.ctx(obj=obj, sections=self.build_fields(obj, errors, request.POST)), status=400)
        obj.save()
        c.after_save(request, obj, created)
        audit(request, "create" if created else "update", obj)
        messages.success(request, f"{c.model._meta.verbose_name.capitalize()} “{obj}” saved.")
        if request.POST.get("_continue"):
            return redirect(f"{c.base_url()}{obj.pk}/")
        return redirect(c.base_url())


class CrudDelete(CrudMixin):
    def get(self, request, pk):
        obj = get_object_or_404(self.crud.queryset(request), pk=pk)
        return render(request, "crud/confirm_delete.html", self.ctx(obj=obj))

    def post(self, request, pk):
        obj = get_object_or_404(self.crud.queryset(request), pk=pk)
        label = str(obj)
        audit(request, "delete", obj)
        obj.delete()
        messages.success(request, f"Deleted “{label}”.")
        return redirect(self.crud.base_url())


class SingletonForm(CrudForm):
    """Edit page for a SingletonModel (settings screens)."""

    def get(self, request, pk=None):
        obj = self.crud.model.get()
        return render(request, self.crud.form_template, self.ctx(obj=obj, sections=self.build_fields(obj), singleton=True))

    def post(self, request, pk=None):
        obj = self.crud.model.get()
        return super().post(request, pk=obj.pk)


class SingletonCrud(Crud):
    can_add = False
    can_delete = False

    @classmethod
    def base_url(cls):
        return f"/{cls.model._meta.app_label}/{cls.slug}/"

    @classmethod
    def urls(cls):
        return [path(f"{cls.slug}/", SingletonForm.as_view(crud=cls), name=f"{cls.model._meta.app_label}-{cls.slug}")]
