"""TRUNCATE of the ledger stays refused — except when the session says on purpose that it empties the whole database.

Django's test runner empties every table between some tests (TransactionTestCase) with one TRUNCATE of all of them;
the ledger's TRUNCATE lock made that fail on PostgreSQL, and every test after it inherited the rows (CI, 18 Dec 2026).
The test runner sets `easysign.allow_truncate` for its own flush only (easyhotspot/test_runner.py). On a box nothing
sets it; whoever could set it could just as well switch the triggers off — and is caught the same way: every entry
carries the hash of the one before, every block is signed, other EasySign servers hold the block hashes
(ledger.verify, sentinel.py). Rows still can't be changed or deleted one by one, with or without it.
"""
from django.db import migrations

TABLES = ["easysign_entry", "easysign_block", "easysign_witness", "easysign_peerblock", "easysign_alarm"]
MSG = "EasySign ledger rows can be added, never changed or removed"


def switch(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as c:
        c.execute("CREATE OR REPLACE FUNCTION easysign_no_truncate() RETURNS trigger AS $$ BEGIN "
                  "IF current_setting('easysign.allow_truncate', true) = 'on' THEN RETURN NULL; END IF; "
                  f"RAISE EXCEPTION '{MSG}'; END; $$ LANGUAGE plpgsql")
        for t in TABLES:
            c.execute(f"DROP TRIGGER IF EXISTS {t}_no_truncate ON {t}")
            c.execute(f"CREATE TRIGGER {t}_no_truncate BEFORE TRUNCATE ON {t} "
                      "FOR EACH STATEMENT EXECUTE PROCEDURE easysign_no_truncate()")


def back(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as c:
        for t in TABLES:
            c.execute(f"DROP TRIGGER IF EXISTS {t}_no_truncate ON {t}")
            c.execute(f"CREATE TRIGGER {t}_no_truncate BEFORE TRUNCATE ON {t} "
                      "FOR EACH STATEMENT EXECUTE PROCEDURE easysign_locked()")
        c.execute("DROP FUNCTION IF EXISTS easysign_no_truncate()")


class Migration(migrations.Migration):
    dependencies = [("easysign", "0002_ledger_locked")]
    operations = [migrations.RunPython(switch, back)]
