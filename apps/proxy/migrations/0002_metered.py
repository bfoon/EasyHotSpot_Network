from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("proxy", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="proxysettings",
            name="metered",
            field=models.BooleanField(default=False,
                                      help_text="Android phones and Windows laptops then wait with automatic app "
                                                "updates, system updates and backups — people can still update by hand",
                                      verbose_name="Tell phones the hotspot Wi-Fi is metered"),
        ),
    ]
