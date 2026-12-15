from django.db import migrations


def forget(apps, schema_editor):
    """Versions already offered kept who wrote them: the Updates page never shows developers' names."""
    Release = apps.get_model("updates", "Release")
    for r in Release.objects.all().only("pk", "author", "commits"):
        commits = [{k: v for k, v in c.items() if k != "author"} if isinstance(c, dict) else c
                   for c in (r.commits or [])]
        if r.author or commits != (r.commits or []):
            Release.objects.filter(pk=r.pk).update(author="", commits=commits)


class Migration(migrations.Migration):

    dependencies = [
        ("updates", "0003_release_kind"),
    ]

    operations = [
        migrations.RunPython(forget, migrations.RunPython.noop),
    ]
