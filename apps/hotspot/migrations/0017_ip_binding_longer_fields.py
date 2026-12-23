# IpBinding: room for a MAC rule's id (a UUID) and for a router's address ranges.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("hotspot", "0016_member_logins_and_clock"),
    ]

    operations = [
        migrations.AlterField(
            model_name="ipbinding",
            name="ros_id",
            field=models.CharField(blank=True, help_text="The binding's .id on the router (the MAC rule's id here)",
                                   max_length=64),
        ),
        migrations.AlterField(
            model_name="ipbinding",
            name="address",
            field=models.CharField(blank=True, max_length=45, verbose_name="IP address"),
        ),
        migrations.AlterField(
            model_name="ipbinding",
            name="to_address",
            field=models.CharField(blank=True, max_length=45),
        ),
    ]
