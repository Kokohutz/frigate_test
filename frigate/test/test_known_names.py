"""Tests for what's kept of people, animals, and other objects that have a name."""

import json
import logging
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from peewee import SqliteDatabase
from peewee_migrate import Router

from frigate.models import Event
from frigate.names.kinds import LABELS, kind_of, labels_of
from frigate.names.pictures import SIDE, choose_area, make_picture
from frigate.util import file

WEB = Path(__file__).parents[2] / "web/src/lib/paths/kinds.ts"


class TestKinds(unittest.TestCase):
    def test_labels(self) -> None:
        self.assertEqual(kind_of("person"), "people")
        self.assertEqual(kind_of("dog"), "animals")
        self.assertIn("cat", labels_of(kind_of("dog")))
        # nothing else is taken for it
        self.assertEqual(kind_of("package"), "package")
        self.assertEqual(labels_of("package"), ("package",))

    @unittest.skipUnless(WEB.exists(), "the web app isn't there")
    def test_the_web_app_has_the_same(self) -> None:
        lists = WEB.read_text().partition("= {")[2].partition("};")[0]
        _, *parts = re.split(r"^  (\w+): ", lists, flags=re.M)
        found = {
            kind: re.findall(r'"(\w+)"', labels)
            for kind, labels in zip(parts[::2], parts[1::2])
        }
        self.assertEqual(found, {kind: list(labels) for kind, labels in LABELS.items()})


class TestPictures(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder)

        for name in ("CLIPS_DIR", "THUMB_DIR"):
            patcher = patch.object(file, name, self.folder)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_shows_head_and_shoulders(self) -> None:
        # somebody who stands there, 100 x 400 pixels
        left, top, side = choose_area(True, (500, 300, 100, 400), 1920, 1080)
        self.assertAlmostEqual(left + side / 2, 550, delta=1)
        self.assertEqual((top, side), (291, 198))

        # somebody who sits
        self.assertGreater(
            choose_area(True, (500, 300, 200, 250), 1920, 1080)[2], 0.7 * 250
        )
        # a dog has its head somewhere else
        _, _, side = choose_area(False, (500, 300, 200, 100), 1920, 1080)
        self.assertEqual(side, 220)
        # from far away, all of them
        self.assertEqual(choose_area(True, (500, 300, 30, 80), 1920, 1080)[2], 88)

    def test_stays_in_the_picture(self) -> None:
        for box in ((-20, -30, 100, 400), (1890, 900, 60, 180), (0, 0, 1920, 1080)):
            for is_person in (True, False):
                left, top, side = choose_area(is_person, box, 1920, 1080)
                self.assertGreaterEqual(min(left, top), 0, box)
                self.assertLessEqual(left + side, 1920, box)
                self.assertLessEqual(top + side, 1080, box)
                self.assertGreater(side, 0)

        self.assertEqual(choose_area(False, (5, 5, 0, 0), 10, 10)[2], 1)

    def event(self, **fields) -> Event:
        event = {"id": "sam", "camera": "front", "label": "person", "data": {}}
        return Event(**{**event, **fields})

    def shape_of(self, picture: bytes | None) -> tuple[int, ...]:
        self.assertIsNotNone(picture)
        return cv2.imdecode(np.frombuffer(picture, np.uint8), cv2.IMREAD_COLOR).shape

    def test_makes_a_picture(self) -> None:
        self.assertIsNone(make_picture(self.event()))
        box = {"box": [0.5, 0.2, 0.1, 0.6]}

        # that's all there is if snapshots are off
        os.mkdir(f"{self.folder}/front")
        thumbnail = np.full((100, 175, 3), 90, np.uint8)
        cv2.imwrite(f"{self.folder}/front/sam.webp", thumbnail)
        self.assertEqual(
            self.shape_of(make_picture(self.event(data=box))), (SIDE, SIDE, 3)
        )

        snapshot = np.zeros((360, 640, 3), np.uint8)
        snapshot[72:288, 320:384] = 255
        path = f"{self.folder}/front-sam-clean.webp"
        cv2.imwrite(path, snapshot)
        picture = make_picture(self.event(data=box))
        self.assertEqual(self.shape_of(picture), (SIDE, SIDE, 3))
        head = cv2.imdecode(np.frombuffer(picture, np.uint8), cv2.IMREAD_GRAYSCALE)
        self.assertGreater(head[SIDE // 2, SIDE // 2], 240)
        self.assertLess(head[SIDE // 2, 4], 15)

        # a file that's damaged
        Path(path).write_bytes(b"?")
        Path(f"{self.folder}/front/sam.webp").write_bytes(b"?")

        with self.assertLogs(level="WARNING"):
            self.assertIsNone(make_picture(self.event(data=box)))


class TestMigration(unittest.TestCase):
    def test_takes_over_names_from_before(self) -> None:
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        database = SqliteDatabase(f"{folder}/frigate.db")
        self.addCleanup(database.close)
        del logging.getLogger("peewee_migrate").handlers[:]
        router = Router(database)
        router.run("044_add_recordings_moved_from")

        for id, label, name, score, start in (
            ("a", "person", "Sam", 1.0, 200),
            ("b", "person", "Sam", 1.0, 100),
            # a model isn't certain
            ("c", "person", "Kim", 0.98, 100),
            ("d", "person", None, None, 100),
            ("e", "dog", "Rex", 1.0, 300),
            ("f", "cat", "Rex", 1, 400),
            ("g", "package", "Mum's", 1.0, 100),
            # recognized by its plate, which has no score
            ("h", "car", "Sam", None, 100),
        ):
            data = {"type": "object"} | ({"sub_label_score": score} if score else {})
            database.execute_sql(
                "INSERT INTO event (id, label, sub_label, camera, start_time, zones, "
                "has_clip, has_snapshot, data) "
                "VALUES (?, ?, ?, 'front', ?, '[]', 1, 1, ?)",
                (id, label, name, start, json.dumps(data)),
            )

        router.run("045_create_known_names")
        rows = "SELECT kind, name, created_at, picture_of FROM knownname ORDER BY kind"
        self.assertEqual(
            list(database.execute_sql(rows)),
            [
                ("animals", "Rex", 300, None),
                ("package", "Mum's", 100, None),
                ("people", "Sam", 100, None),
            ],
        )

        router.rollback()
        self.assertNotIn("knownname", database.get_tables())
