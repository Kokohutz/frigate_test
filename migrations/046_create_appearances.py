"""Peewee migrations -- 046_create_appearances.py."""

import peewee as pw

SQL = pw.SQL


def migrate(migrator, database, fake=False, **kwargs):
    migrator.sql(
        'CREATE TABLE IF NOT EXISTS "appearance" ('
        '"event" VARCHAR(30) NOT NULL PRIMARY KEY, '
        '"time" DATETIME NOT NULL, '
        '"models" VARCHAR(40), '
        '"stage" INTEGER NOT NULL, '
        '"tries" INTEGER NOT NULL, '
        '"faces" BLOB, '
        '"quality" JSON, '
        '"detail" JSON, '
        '"places" JSON, '
        '"clothes" BLOB, '
        '"person" INTEGER, '
        '"by_hand" INTEGER NOT NULL, '
        '"ruled_out" JSON)'
    )
    # those who have a name are compared with everybody else
    migrator.sql(
        'CREATE INDEX IF NOT EXISTS "appearance_person_time" '
        'ON "appearance" ("person", "time")'
    )


def rollback(migrator, database, fake=False, **kwargs):
    migrator.sql('DROP TABLE IF EXISTS "appearance"')
