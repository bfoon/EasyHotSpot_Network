"""Migration operations that survive a rollback.

A rollback puts back the code and the database snapshot taken before an update. Until 14 Dec 2026 the restore
(`pg_restore --clean`) replaced only the tables the snapshot had: a table that the rolled-back update had created stayed
behind, while django_migrations went back to not knowing it. The next install then stopped at
`relation "taptap_fleetcheckin" already exists` and rolled itself back again — found in the field.

The updater now removes such tables during a restore. Migrations that boxes may already have rolled back with the
older updater use CreateModelOrAdopt: it creates the table, or adopts the one left behind (made by this same migration,
so the same columns, indexes and constraints), keeping what is in it.
"""
from django.db import migrations


class CreateModelOrAdopt(migrations.CreateModel):
    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        model = to_state.apps.get_model(app_label, self.name)
        conn = schema_editor.connection
        with conn.cursor() as cursor:
            tables = conn.introspection.table_names(cursor)
        if model._meta.db_table in tables:
            return                          # left behind by a rollback: adopt it as it is
        super().database_forwards(app_label, schema_editor, from_state, to_state)

    def describe(self):
        return f"Create model {self.name} (or adopt the table a rollback left behind)"
