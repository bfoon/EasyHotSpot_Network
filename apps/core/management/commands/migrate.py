"""Django's own `migrate`, with patience. A box that is very busy (a build, a full disk queue, little memory) may need a
minute to accept a connection to its database; that is no reason to undo a whole update (found in the field, 28 Dec 2026:
"connection timeout expired", rolled back). So first the database gets time to answer, then the migrations run as always.
It sits here, and not only in the updater, because an update is still carried out by the updater of the version before."""
import time

from django.core.management.commands.migrate import Command as Migrate
from django.db import OperationalError, connections

PATIENCE = 900                    # seconds until it gives up
EACH = 60                         # seconds one connection may take (the web pages give up after 10)
PERMANENT = ("password authentication failed", "does not exist", "no pg_hba.conf entry", "role ")


class Command(Migrate):
    def handle(self, *args, **options):
        self.wait(connections[options["database"]])
        return super().handle(*args, **options)

    def wait(self, db, patience=PATIENCE):
        if db.vendor != "postgresql" or db.connection is not None:
            return
        opts = db.settings_dict.setdefault("OPTIONS", {})
        opts["connect_timeout"] = max(EACH, int(opts.get("connect_timeout") or 0))
        end, told = time.monotonic() + patience, False
        while True:
            try:
                db.ensure_connection()
                break
            except OperationalError as e:
                db.close()
                if any(x in str(e) for x in PERMANENT) or time.monotonic() >= end:
                    raise
                if not told:
                    self.stdout.write("The database is slow to answer: the box is very busy. Waiting for it (up to 15 minutes)…")
                    told = True
                time.sleep(5)
        if told:
            self.stdout.write("The database answers.")
