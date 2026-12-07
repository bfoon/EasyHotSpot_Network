from django.db import migrations


def default_packs(apps, schema_editor):
    """New and upgraded boxes get the recommended rule packs (they take effect at the next Apply)."""
    from apps.firewall.presets import install_defaults
    install_defaults(apps)


class Migration(migrations.Migration):
    # separate from the schema change: PostgreSQL refuses to add the index while inserted rows have pending triggers
    dependencies = [("firewall", "0002_rule_packs")]
    operations = [migrations.RunPython(default_packs, migrations.RunPython.noop)]
