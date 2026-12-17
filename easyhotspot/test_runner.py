"""The test runner: Django's, plus a tidy end on PostgreSQL.

Some code under test starts daemon threads (CoA and disconnect messages, partner lookups) that may still hold a
database connection when the last test finishes; PostgreSQL then refuses to drop the test database ("is being
accessed by other users") and the run fails although every test passed. Before dropping it, end those sessions —
and say which query they were running, so the thread that left it is easy to find."""
from django.db import connections
from django.test.runner import DiscoverRunner


class Runner(DiscoverRunner):
    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)
        from django.conf import settings
        settings.BACKGROUND_ACTIONS = False      # tests post and read in one transaction; tests of it switch it on

    def teardown_databases(self, old_config, **kwargs):
        for alias in connections:
            conn = connections[alias]
            if conn.vendor != "postgresql":
                continue
            try:
                with conn.cursor() as c:
                    c.execute("SELECT pid, state, left(query, 160) FROM pg_stat_activity "
                              "WHERE datname = current_database() AND pid <> pg_backend_pid()")
                    stray = c.fetchall()
                    for pid, state, query in stray:
                        print(f"\nA test left a database session open (pid {pid}, {state}): {query}")
                        c.execute("SELECT pg_terminate_backend(%s)", [pid])
            except Exception as e:                 # noqa: BLE001 — never hide the real teardown error behind this one
                print(f"\nCould not check for leftover database sessions: {e}")
        super().teardown_databases(old_config, **kwargs)
