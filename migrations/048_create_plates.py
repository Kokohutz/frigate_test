"""Peewee migrations -- 048_create_plates.py."""

import peewee as pw

SQL = pw.SQL


def migrate(migrator, database, fake=False, **kwargs):
    migrator.sql(
        'CREATE TABLE IF NOT EXISTS "platereading" ('
        '"event" VARCHAR(30) NOT NULL PRIMARY KEY, '
        '"time" DATETIME NOT NULL, '
        '"models" VARCHAR(40), '
        '"stage" INTEGER NOT NULL, '
        '"tries" INTEGER NOT NULL, '
        '"text" VARCHAR(20), '
        '"certainty" REAL, '
        '"evidence" BLOB, '
        '"votes" REAL, '
        '"width" REAL, '
        '"picture" BLOB, '
        '"by_hand" INTEGER NOT NULL, '
        '"ruled_out" INTEGER)'
    )
    # the latest ones with a plate are what somebody wants to see
    migrator.sql(
        'CREATE INDEX IF NOT EXISTS "platereading_time" ON "platereading" ("time")'
    )
    migrator.sql(
        'CREATE TABLE IF NOT EXISTS "knownplate" ('
        '"pooled" VARCHAR(20) NOT NULL PRIMARY KEY, '
        '"text" VARCHAR(20) NOT NULL, '
        '"vehicle" INTEGER NOT NULL, '
        '"created_at" DATETIME NOT NULL)'
    )
    migrator.sql(
        'CREATE INDEX IF NOT EXISTS "knownplate_vehicle" ON "knownplate" ("vehicle")'
    )


def rollback(migrator, database, fake=False, **kwargs):
    migrator.sql('DROP TABLE IF EXISTS "knownplate"')
    migrator.sql('DROP TABLE IF EXISTS "platereading"')
