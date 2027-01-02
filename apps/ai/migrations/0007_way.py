from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("ai", "0006_crew"),
    ]

    operations = [
        migrations.AddField("aisettings", "first", models.CharField(blank=True, choices=[("outside", "An outside AI first, the box helps"), ("box", "The box first, an outside AI helps")], max_length=8, default=""), preserve_default=False),
        migrations.AddField("aisettings", "docs_first", models.CharField(blank=True, choices=[("outside", "An outside AI first, the box helps"), ("box", "The box first, an outside AI helps"), ("only", "Only the box")], max_length=8, default=""), preserve_default=False),
        migrations.AddField("aisettings", "patience", models.PositiveIntegerField(default=120)),
    ]
