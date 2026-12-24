"""Peewee migrations -- 043_add_recordings_second_look.py."""

import peewee as pw

SQL = pw.SQL


def migrate(migrator, database, fake=False, **kwargs):
    # nullable: nobody has looked at existing recordings a second time
    migrator.sql('ALTER TABLE "recordings" ADD COLUMN "second_look" INTEGER')
    # nothing can be found where nothing moved
    migrator.sql(
        'CREATE INDEX IF NOT EXISTS "recordings_second_look" ON "recordings" '
        '("camera", "second_look", "start_time", "objects") '
        "WHERE motion > 0 AND stream_type = 'main'"
    )


def rollback(migrator, database, fake=False, **kwargs):
    migrator.sql('DROP INDEX IF EXISTS "recordings_second_look"')
    migrator.sql('ALTER TABLE "recordings" DROP COLUMN "second_look"')
