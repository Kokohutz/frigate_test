"""Peewee migrations -- 044_add_recordings_moved_from.py."""

import peewee as pw

SQL = pw.SQL


def migrate(migrator, database, fake=False, **kwargs):
    # nullable: the camera itself has recorded nearly all of them
    migrator.sql('ALTER TABLE "recordings" ADD COLUMN "moved_from" VARCHAR(20)')


def rollback(migrator, database, fake=False, **kwargs):
    migrator.sql('ALTER TABLE "recordings" DROP COLUMN "moved_from"')
