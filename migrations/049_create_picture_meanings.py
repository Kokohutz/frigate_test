"""Peewee migrations -- 049_create_picture_meanings.py."""

import peewee as pw

SQL = pw.SQL


def migrate(migrator, database, fake=False, **kwargs):
    migrator.sql(
        'CREATE TABLE IF NOT EXISTS "picturemeaning" ('
        '"event" VARCHAR(30) NOT NULL PRIMARY KEY, '
        '"kind" VARCHAR(40) NOT NULL, '
        '"numbers" BLOB)'
    )
    migrator.sql(
        'CREATE TABLE IF NOT EXISTS "knownwords" ('
        '"text" VARCHAR(200) NOT NULL PRIMARY KEY, '
        '"kind" VARCHAR(40) NOT NULL, '
        '"numbers" BLOB NOT NULL, '
        '"by_admin" INTEGER NOT NULL, '
        '"used_at" DATETIME NOT NULL)'
    )


def rollback(migrator, database, fake=False, **kwargs):
    migrator.sql('DROP TABLE IF EXISTS "knownwords"')
    migrator.sql('DROP TABLE IF EXISTS "picturemeaning"')
