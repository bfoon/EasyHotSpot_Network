"""Updates come from engine/update_source.py only: the old repository / branch / token settings are reset to it."""
from django.db import migrations, models


def lock(apps, schema_editor):
    from engine.update_source import BRANCH, REPO
    UpdateSettings = apps.get_model("updates", "UpdateSettings")
    UpdateSettings.objects.update(repo=REPO, branch=BRANCH, token="", last_error="")


class Migration(migrations.Migration):

    dependencies = [
        ("updates", "0001_initial"),
    ]

    operations = [
        migrations.AlterField(
            model_name="updatesettings",
            name="repo",
            field=models.CharField(default="bfoon/EasyHotSpot_Network", editable=False,
                                   help_text="Not used — see engine/update_source.py", max_length=120),
        ),
        migrations.AlterField(
            model_name="updatesettings",
            name="branch",
            field=models.CharField(default="master", editable=False, help_text="Not used — see engine/update_source.py",
                                   max_length=80),
        ),
        migrations.AlterField(
            model_name="updatesettings",
            name="token",
            field=models.CharField(blank=True, editable=False, help_text="Not used — see engine/update_source.py",
                                   max_length=200),
        ),
        migrations.RunPython(lock, migrations.RunPython.noop),
    ]
