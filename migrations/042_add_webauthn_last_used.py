"""Peewee migrations -- 042_add_webauthn_last_used.py."""

import peewee as pw

SQL = pw.SQL


def migrate(migrator, database, fake=False, **kwargs):
    # nullable: existing passkeys have never been used to sign in
    migrator.sql('ALTER TABLE "webauthn_credentials" ADD COLUMN "last_used" REAL')


def rollback(migrator, database, fake=False, **kwargs):
    pass
