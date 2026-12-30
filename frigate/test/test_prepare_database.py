"""The script that lets Frigate write to the folder of its database."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPOSITORY = Path(__file__).parents[2]
SCRIPT = REPOSITORY / "docker/main/rootfs/usr/local/bin/prepare-database"
INSTALLED = Path("/usr/local/bin/prepare-database")


@unittest.skipUnless(
    os.name == "posix" and os.getuid() == 0 and (SCRIPT.exists() or INSTALLED.exists()),
    "only root can give away folders",
)
class TestPrepareDatabase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "db"
        self.folder.mkdir()

    def prepare(self, path: str | Path = "", config: str = "") -> str:
        config_file = self.folder.parent / "config.yml"
        config_file.write_text(config)
        script = SCRIPT if SCRIPT.exists() else INSTALLED
        return subprocess.run(
            ["bash", str(script), "1234", "2345"],
            env={
                "PATH": os.environ["PATH"],
                "CONFIG_FILE": str(config_file),
                "FRIGATE_DB_PATH": str(path),
            },
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    def owner(self, path: Path) -> tuple[int, int]:
        about = path.lstat()
        return about.st_uid, about.st_gid

    def test_gives_a_new_volume_to_frigate(self):
        log = self.prepare(self.folder / "frigate.db")

        self.assertEqual(self.owner(self.folder), (1234, 2345))
        self.assertIn("belongs to 1234:2345 now", log)
        # there's nothing to do the next time
        self.assertEqual(self.prepare(self.folder / "frigate.db"), "")

    def test_creates_the_folder(self):
        self.prepare(self.folder / "deeper" / "frigate.db")
        self.assertEqual(self.owner(self.folder / "deeper"), (1234, 2345))

    def test_only_touches_the_database(self):
        for name in ("frigate.db", "frigate.db-wal", "other.db"):
            (self.folder / name).touch()

        (self.folder / "frigate.db-shm").symlink_to(self.folder / "other.db")
        self.prepare(self.folder / "frigate.db")

        self.assertEqual(self.owner(self.folder / "frigate.db"), (1234, 2345))
        self.assertEqual(self.owner(self.folder / "frigate.db-wal"), (1234, 2345))
        self.assertEqual(self.owner(self.folder / "other.db"), (0, 0))
        self.assertEqual(self.owner(self.folder / "frigate.db-shm"), (0, 0))

    def test_leaves_folders_of_the_system_alone(self):
        before = self.owner(Path("/etc"))

        for path in ("/etc/frigate.db", "/tmp/../etc/frigate.db"):
            with self.subTest(path=path):
                self.assertIn("belongs to the system", self.prepare(path))
                self.assertEqual(self.owner(Path("/etc")), before)

    def test_does_nothing_for_the_standard_folder(self):
        for path in ("", "/config/frigate.db", "relative/frigate.db"):
            with self.subTest(path=path):
                self.assertEqual(self.prepare(path), "")
