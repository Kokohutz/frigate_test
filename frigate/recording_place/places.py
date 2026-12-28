"""Finds out whether recordings can go to the chosen folder, and remembers the former ones."""

import logging
import os
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import asdict, replace
from typing import Any

from pydantic import BaseModel, ConfigDict
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from frigate.config import FrigateConfig
from frigate.config.second_disk import tidy_path
from frigate.const import CONFIG_DIR
from frigate.notices import raise_notice, resolve_notice
from frigate.second_disk import get_second_disk
from frigate.second_disk.folder import (
    RECORDINGS,
    Look,
    Problem,
    find_disks,
    look_at,
    read_marker,
    space_of,
    write_marker,
)
from frigate.second_disk.patience import NotAnswering, Patience
from frigate.second_disk.recordings import below, count_and_size, ends, span
from frigate.util.config import find_config_file

from . import recordings_folder, set_recordings_folder, standard_folder

logger = logging.getLogger(__name__)

STATE_FILE = os.path.join(CONFIG_DIR, "recording_places.json")
NOTICE = "recording_place_problem"


class State(BaseModel):
    """What has to be known after a restart."""

    model_config = ConfigDict(frozen=True)

    # the folders that were chosen so far, by the ids in their markers
    places: dict[str, str] = {}


class RecordingPlaces:
    """The standard folder, and those that somebody has chosen.

    A recording stays where it is, and the database knows its place. So another choice
    only counts for new recordings.
    """

    def __init__(self, get_config: Callable[[], FrigateConfig]) -> None:
        self._get_config = get_config
        self._ask = Patience("recording_place").ask
        self._lock = threading.Lock()
        self._state = self._load()

        # what was chosen when Frigate started, and why that isn't possible
        self.chosen = ""
        self.problem: Problem | None = None
        self.detail: str | None = None

    # At the start

    def decide(self) -> str:
        """Find the folder for all recordings until Frigate starts again.

        If there's a problem with the chosen one, that's the standard folder. Recordings
        in the wrong place are better than none.
        """
        self.chosen = path = self._get_config().record.path
        self.problem, self.detail = None, None
        set_recordings_folder(None)

        if path:
            look = self._settle(path)
            self.problem, self.detail = look.problem, look.detail

            if look.problem:
                detail = f" ({look.detail})" if look.detail else ""
                logger.error(
                    f"Unable to record to {path}: {look.problem.value}{detail}. "
                    f"Recordings go to {standard_folder()} until Frigate starts again"
                )
            else:
                set_recordings_folder(os.path.join(path, RECORDINGS))
                logger.info(f"Recordings go to {recordings_folder()}")

        return recordings_folder()

    def _settle(self, path: str) -> Look:
        """Look at a folder, and make it ready."""
        look = self.examine(path)

        if look.problem:
            return look

        try:
            marker = look.marker or self._ask(lambda: write_marker(path))
        except NotAnswering:
            return replace(look, problem=Problem.not_answering)
        except OSError as error:
            return replace(look, problem=Problem.failed, detail=error.strerror)

        if self._state.places.get(marker) != path:
            self._remember(self._state.places | {marker: path})

        return look

    # What others need to know

    def examine(self, path: str) -> Look:
        """What speaks against recording to a folder."""
        some = self._some_recordings(path)

        try:
            look = self._ask(lambda: look_at(path, some, is_main=True))
        except NotAnswering:
            return Look(Problem.not_answering)

        if look.problem or look.has_recordings or self._knows(look.marker):
            return look
        if look.marker is not None:
            return replace(look, problem=Problem.foreign)
        if some or path in self._state.places.values():
            return replace(look, problem=Problem.missing)

        return look

    def _knows(self, marker: str | None) -> bool:
        """Whether this Frigate has made the marker, if there is one."""
        second_disk = get_second_disk()
        return marker in self._state.places or bool(
            second_disk and second_disk.knows(marker)
        )

    def _some_recordings(self, path: str) -> list[str]:
        """Some files that should be in a folder.

        This is needed before the models can use the database.
        """
        folder = os.path.join(path, RECORDINGS)
        database = self._get_config().database.path

        try:
            connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
        except sqlite3.Error:
            return []

        try:
            return [
                file
                for order in ("ASC", "DESC")
                for (file,) in connection.execute(
                    "SELECT path FROM recordings WHERE path > ? AND path < ? "
                    f"ORDER BY path {order} LIMIT 3",
                    (f"{folder}/", f"{folder}0"),
                )
            ]
        except sqlite3.Error:
            return []
        finally:
            connection.close()

    def folders(self) -> list[str]:
        """Every folder with recordings besides the standard one."""
        folders = [
            os.path.join(path, RECORDINGS) for path in self._state.places.values()
        ]
        return [folder for folder in folders if folder != self._second_folder()]

    def away(self) -> list[str]:
        """The folders whose recordings can't be reached now."""
        second = self._second_folder()
        return [
            os.path.join(path, RECORDINGS)
            for marker, path in self._state.places.items()
            if os.path.join(path, RECORDINGS) != second
            and not self._is_there(marker, path)
        ]

    @staticmethod
    def _second_folder() -> str | None:
        """This one is somebody else's business now, and may be asleep."""
        second_disk = get_second_disk()
        return second_disk.recordings if second_disk else None

    def _is_there(self, marker: str, path: str) -> bool:
        try:
            return (
                self._ask(lambda: read_marker(os.path.join(path, RECORDINGS))) == marker
            )
        except (NotAnswering, OSError):
            return False

    def check(self) -> None:
        """Find out whether the chosen folder still works, and tell if it doesn't."""
        if not self.chosen:
            resolve_notice(NOTICE)
            return

        problem = self.problem

        if recordings_folder() != standard_folder():
            look = self.examine(self.chosen)
            problem = self.problem = look.problem
            self.detail = look.detail

        if problem:
            raise_notice(NOTICE, params={"folder": self.chosen})
        else:
            resolve_notice(NOTICE)

    # What to remember

    def _load(self) -> State:
        try:
            with open(STATE_FILE) as file:
                return State.model_validate_json(file.read())
        except FileNotFoundError:
            pass
        except Exception:
            # the database knows the folders, too
            logger.exception(f"Unable to read {STATE_FILE}")

        return State()

    def _remember(self, places: dict[str, str]) -> None:
        with self._lock:
            self._state = State(places=places)
            temporary = f"{STATE_FILE}.new"

            try:
                with open(temporary, "w") as file:
                    file.write(self._state.model_dump_json())

                os.replace(temporary, STATE_FILE)
            except OSError as error:
                logger.error(f"Unable to write {STATE_FILE}: {error.strerror}")

    # For the web app

    def status(self) -> dict[str, Any]:
        """Where recordings are, and where they could go. Sizes are in MiB."""
        chosen = _saved_path(self.chosen)
        current = recordings_folder()
        away = self.away()
        folders = dict.fromkeys([current, standard_folder(), *self.folders()])
        return {
            "path": _base(current),
            "standard_path": _base(standard_folder()),
            "chosen": chosen or _base(standard_folder()),
            # recordings only go somewhere else after a restart
            "needs_restart": chosen != self.chosen,
            "problem": self.problem,
            "detail": self.detail,
            "places": [
                self._describe(folder, folder in away)
                for folder in folders
                if folder in (current, standard_folder()) or ends(folder)[0]
            ],
            "disks": self._find_disks(),
        }

    def _describe(self, folder: str, is_away: bool) -> dict[str, Any]:
        count, size = count_and_size(below(folder))
        oldest, newest = span(folder)
        space = None

        if not is_away:
            try:
                space = asdict(self._ask(lambda: space_of(folder)))
            except (NotAnswering, OSError):
                is_away = True

        return {
            "path": _base(folder),
            "is_away": is_away,
            "space": space,
            "count": count,
            "size": size,
            "oldest": oldest,
            "newest": newest,
        }

    def _find_disks(self) -> list[dict[str, Any]]:
        database = self._get_config().database.path

        try:
            return self._ask(
                lambda: [
                    {"path": path, "space": asdict(space)}
                    for path, space in find_disks(database, is_main=True)
                ]
            )
        except (NotAnswering, OSError):
            return []


def _saved_path(otherwise: str) -> str:
    """The folder in the settings that count from the next start.

    It isn't in the running configuration, as saving it only changes the file.
    """
    try:
        with open(find_config_file(), encoding="utf-8") as file:
            saved = YAML(typ="safe").load(file)

        path = ((saved or {}).get("record") or {}).get("path")
        return tidy_path(path or "")
    except (OSError, ValueError, AttributeError, TypeError, YAMLError):
        # Frigate wouldn't start with that one either
        return otherwise


def _base(folder: str) -> str:
    """What somebody would choose to get this folder."""
    return os.path.dirname(folder)
