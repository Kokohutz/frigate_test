"""Peewee migrations -- 045_create_known_names.py."""

import peewee as pw

SQL = pw.SQL

# a dog may have been taken for a cat, but it's still called the same
KINDS = {
    "people": ("person", "face", "baby", "baby_stroller"),
    "vehicles": (
        *("car", "vehicle", "truck", "van", "bus", "school_bus", "garbage_truck"),
        *("motorcycle", "bicycle", "rickshaw", "train", "boat", "airplane"),
        "license_plate",
    ),
    "animals": (
        *("animal", "bird", "cat", "dog", "horse", "sheep", "cow", "goat"),
        *("elephant", "bear", "zebra", "giraffe", "kangaroo", "deer", "fox"),
        *("squirrel", "rabbit", "raccoon", "skunk", "possum", "rodent"),
    ),
}


def migrate(migrator, database, fake=False, **kwargs):
    migrator.sql(
        'CREATE TABLE IF NOT EXISTS "knownname" ('
        '"id" INTEGER NOT NULL PRIMARY KEY, '
        '"kind" VARCHAR(20) NOT NULL, '
        '"name" VARCHAR(100) NOT NULL, '
        '"created_at" DATETIME NOT NULL, '
        '"picture" BLOB, '
        '"picture_of" VARCHAR(30), '
        '"camera" VARCHAR(20))'
    )
    migrator.sql(
        'CREATE UNIQUE INDEX IF NOT EXISTS "knownname_kind_name" '
        'ON "knownname" ("kind", "name")'
    )
    # those that somebody has typed in already. Models are never that certain
    kinds = " ".join(
        f"WHEN \"label\" IN ({', '.join(repr(label) for label in labels)}) THEN '{kind}'"
        for kind, labels in KINDS.items()
    )
    migrator.sql(
        'INSERT OR IGNORE INTO "knownname" ("kind", "name", "created_at") '
        f'SELECT CASE {kinds} ELSE "label" END AS "kind", "sub_label", MIN("start_time") '
        'FROM "event" WHERE "sub_label" IS NOT NULL AND "sub_label" != \'\' '
        "AND json_extract(\"data\", '$.sub_label_score') = 1 "
        'GROUP BY "kind", "sub_label"'
    )
    # tells who was seen when, and who has no name yet, without reading the objects
    migrator.sql(
        'CREATE INDEX IF NOT EXISTS "event_names" '
        'ON "event" ("label", "sub_label", "start_time", "camera", "id")'
    )


def rollback(migrator, database, fake=False, **kwargs):
    migrator.sql('DROP INDEX IF EXISTS "event_names"')
    migrator.sql('DROP TABLE IF EXISTS "knownname"')
