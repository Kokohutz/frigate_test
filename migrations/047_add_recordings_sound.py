"""Peewee migrations -- 047_add_recordings_sound.py."""

import peewee as pw

SQL = pw.SQL


def migrate(migrator, database, fake=False, **kwargs):
    # nullable: nobody listens to existing recordings anymore
    migrator.sql('ALTER TABLE "recordings" ADD COLUMN "sound" REAL')
    # only those that nobody has listened to yet, the most remarkable ones first
    migrator.sql(
        'CREATE INDEX IF NOT EXISTS "recordings_sound" ON "recordings" '
        '("sound", "start_time") WHERE sound > 0'
    )


def rollback(migrator, database, fake=False, **kwargs):
    migrator.sql('DROP INDEX IF EXISTS "recordings_sound"')
    migrator.sql('ALTER TABLE "recordings" DROP COLUMN "sound"')
