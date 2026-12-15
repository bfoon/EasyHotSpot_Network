"""The ledger tables accept new rows only: the database itself refuses to change or remove one.

Not even the app can — a bug, a careless admin with a database shell, a script: all get an error. Whoever turns these
triggers off to rewrite history is still caught: every entry carries the hash of the one before, every block is
signed, and other EasySign servers hold the block hashes as they were (ledger.verify, sentinel.py).
"""
from django.db import migrations

TABLES = ["easysign_entry", "easysign_block", "easysign_witness", "easysign_peerblock", "easysign_alarm"]
MSG = "EasySign ledger rows can be added, never changed or removed"


def lock(apps, schema_editor):
    vendor = schema_editor.connection.vendor
    with schema_editor.connection.cursor() as c:
        if vendor == "postgresql":
            c.execute("CREATE OR REPLACE FUNCTION easysign_locked() RETURNS trigger AS $$ "
                      f"BEGIN RAISE EXCEPTION '{MSG}'; END; $$ LANGUAGE plpgsql")
            for t in TABLES:
                c.execute(f"CREATE TRIGGER {t}_locked BEFORE UPDATE OR DELETE ON {t} "
                          "FOR EACH ROW EXECUTE PROCEDURE easysign_locked()")
                c.execute(f"CREATE TRIGGER {t}_no_truncate BEFORE TRUNCATE ON {t} "
                          "FOR EACH STATEMENT EXECUTE PROCEDURE easysign_locked()")
        elif vendor == "sqlite":
            for t in TABLES:
                for op in ("UPDATE", "DELETE"):
                    c.execute(f"CREATE TRIGGER {t}_no_{op.lower()} BEFORE {op} ON {t} "
                              f"BEGIN SELECT RAISE(ABORT, '{MSG}'); END")


def unlock(apps, schema_editor):
    vendor = schema_editor.connection.vendor
    with schema_editor.connection.cursor() as c:
        for t in TABLES:
            if vendor == "postgresql":
                c.execute(f"DROP TRIGGER IF EXISTS {t}_locked ON {t}")
                c.execute(f"DROP TRIGGER IF EXISTS {t}_no_truncate ON {t}")
            elif vendor == "sqlite":
                c.execute(f"DROP TRIGGER IF EXISTS {t}_no_update")
                c.execute(f"DROP TRIGGER IF EXISTS {t}_no_delete")
        if vendor == "postgresql":
            c.execute("DROP FUNCTION IF EXISTS easysign_locked()")


class Migration(migrations.Migration):
    dependencies = [("easysign", "0001_initial")]
    operations = [migrations.RunPython(lock, unlock)]
