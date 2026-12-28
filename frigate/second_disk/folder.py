"""Is there really a second disk behind a folder, and may Frigate use it?

Everything here asks the file system, so it can hang for as long as a network
drive doesn't answer. SecondDisk only calls it with a time limit.
"""

import os
import re
import secrets
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum

from frigate.const import CACHE_DIR, CLIPS_DIR, CONFIG_DIR, EXPORT_DIR
from frigate.recording_place import recordings_folder, standard_folder
from frigate.util.ownership import chown_to_runtime

# Frigate's own folder on the second disk, which may hold other things as well
RECORDINGS = "recordings"

# A folder where a disk isn't mounted looks like an empty disk. This file in
# RECORDINGS tells the difference, and which Frigate the recordings belong to.
MARKER = "frigate.txt"
MARKER_TEXT = """\
Frigate keeps recordings in this folder. This file tells it that the
disk is connected, so please leave it here.

id: {id}
"""

IN_MEMORY = ("tmpfs", "ramfs", "devtmpfs")

# what else is mounted in a container without being a disk
NO_DISK = IN_MEMORY + (
    "autofs",
    "binfmt_misc",
    "bpf",
    "cgroup",
    "cgroup2",
    "configfs",
    "debugfs",
    "devpts",
    "efivarfs",
    "fuse.lxcfs",
    "fusectl",
    "hugetlbfs",
    "iso9660",
    "mqueue",
    "nsfs",
    "overlay",
    "proc",
    "pstore",
    "rpc_pipefs",
    "securityfs",
    "selinuxfs",
    "squashfs",
    "sysfs",
    "tracefs",
)


class Problem(str, Enum):
    """Why recordings can't move to a folder."""

    unset = "unset"
    invalid = "invalid"
    # Frigate keeps other things there
    own_folder = "own_folder"
    not_found = "not_found"
    # it's there, but nobody has mounted a disk
    in_container = "in_container"
    in_memory = "in_memory"
    same_disk = "same_disk"
    read_only = "read_only"
    not_allowed = "not_allowed"
    # it was there before, and now it isn't, or it's another one
    missing = "missing"
    # with recordings of another Frigate
    foreign = "foreign"
    not_answering = "not_answering"
    failed = "failed"


@dataclass(frozen=True)
class Mount:
    point: str
    device: str
    kind: str
    is_read_only: bool


@dataclass(frozen=True)
class Space:
    """The size of a disk and what's left of it, in MiB."""

    total: float
    used: float
    free: float
    kind: str = ""


@dataclass(frozen=True)
class Look:
    """What a look at a folder has shown."""

    problem: Problem | None = None
    # what the system says about it
    detail: str | None = None
    space: Space | None = None
    # the id in the marker, "" if it's damaged, None without a marker
    marker: str | None = None
    has_recordings: bool = False
    is_writable: bool = False


def get_mounts() -> list[Mount]:
    """Everything that is mounted here, the last one on top."""
    mounts: list[Mount] = []

    try:
        with open("/proc/self/mountinfo") as file:
            lines = file.read().splitlines()
    except OSError:
        return mounts

    for line in lines:
        # 36 35 98:0 /folder /media/disk rw,noatime master:1 - ext4 /dev/sdb1 rw
        left, _, right = line.partition(" - ")
        fields, kinds = left.split(), right.split()

        if len(fields) < 6 or not kinds:
            continue

        options = fields[5].split(",") + (kinds[2].split(",") if kinds[2:] else [])
        mounts.append(
            Mount(
                point=re.sub(
                    r"\\([0-7]{3})", lambda code: chr(int(code[1], 8)), fields[4]
                ),
                device=fields[2],
                kind=kinds[0],
                is_read_only="ro" in options,
            )
        )

    return mounts


def is_in(path: str, folder: str) -> bool:
    """Whether a path is this folder or below it."""
    return f"{path}/".startswith(f"{folder.rstrip('/')}/")


def mount_of(path: str, mounts: list[Mount]) -> Mount | None:
    """The mount that a path is on."""
    found = None

    for mount in mounts:
        if is_in(path, mount.point) and (
            found is None or len(mount.point) >= len(found.point)
        ):
            found = mount

    return found


def _is_container(mounts: list[Mount]) -> bool:
    root = mount_of("/", mounts)
    return (
        os.path.exists("/.dockerenv")
        or os.path.exists("/run/.containerenv")
        or (root is not None and root.kind == "overlay")
    )


def space_of(path: str, kind: str = "") -> Space:
    usage = shutil.disk_usage(path)
    mib = pow(2, 20)
    return Space(
        round(usage.total / mib, 1),
        round(usage.used / mib, 1),
        round(usage.free / mib, 1),
        kind,
    )


def _is_same_disk(path: str) -> bool:
    """Whether it's the disk that new recordings go to."""
    if os.stat(path).st_dev == os.stat(recordings_folder()).st_dev:
        # some virtual machines show all disks of their host as one device
        return (
            shutil.disk_usage(path).total
            == shutil.disk_usage(recordings_folder()).total
        )

    # the parts of a btrfs or ZFS pool look like disks of their own, but share
    # the free space. Somebody may write to it between two questions.
    for _ in range(3):
        free = shutil.disk_usage(path).free

        if free and free == shutil.disk_usage(recordings_folder()).free:
            return True

    return False


def look_at(path: str, recordings: list[str], is_main: bool = False) -> Look:
    """What there is to say about a folder.

    Args:
        path: The folder
        recordings: Some files that should be there
        is_main: Whether it's for new recordings, not for older ones
    """
    if not path:
        return Look(Problem.unset)
    if not path.startswith("/") or path.startswith("//") or not path.isprintable():
        return Look(Problem.invalid)

    own_folders = [standard_folder(), CLIPS_DIR, EXPORT_DIR, CACHE_DIR, CONFIG_DIR]

    if not is_main:
        own_folders.append(recordings_folder())

    if any(is_in(path, own) or is_in(own, path) for own in own_folders):
        return Look(Problem.own_folder)

    try:
        # a network drive that has gone away says so here
        if not os.path.isdir(path) and os.stat(path):
            return Look(Problem.not_found)

        mounts = get_mounts()
        mount = mount_of(os.path.realpath(path), mounts)
        space = space_of(path, mount.kind if mount else "")
        own = os.path.join(path, RECORDINGS)
        marker = read_marker(own)
        is_writable = os.access(own if os.path.isdir(own) else path, os.W_OK | os.X_OK)
        problem = None

        if space.kind in IN_MEMORY:
            problem = Problem.in_memory
        elif _is_container(mounts) and os.stat(path).st_dev == os.stat("/").st_dev:
            problem = Problem.in_container
        elif not is_main and (
            _is_same_disk(path)
            or (marker and marker == read_marker(recordings_folder()))
        ):
            problem = Problem.same_disk
        elif os.statvfs(path).f_flag & os.ST_RDONLY:
            problem = Problem.read_only
        elif not is_writable:
            problem = Problem.not_allowed

        return Look(
            problem,
            space=space,
            marker=marker,
            has_recordings=any(os.path.exists(file) for file in recordings),
            is_writable=is_writable,
        )
    except (FileNotFoundError, NotADirectoryError):
        return Look(Problem.not_found)
    except PermissionError:
        return Look(Problem.not_allowed)
    except OSError as error:
        return Look(Problem.failed, detail=error.strerror)


def find_disks(database: str, is_main: bool = False) -> Iterator[tuple[str, Space]]:
    """The folders where another disk is mounted that could take recordings.

    Args:
        database: Where the database is
        is_main: Whether it's for new recordings, not for older ones
    """
    mounts = get_mounts()

    first = standard_folder() if is_main else recordings_folder()

    # what's on the same disk as these isn't a second one
    known = {
        mount.device
        for path in ("/", first)
        if (mount := mount_of(os.path.realpath(path), mounts))
    }
    own = [CONFIG_DIR, standard_folder(), first, CLIPS_DIR, EXPORT_DIR, CACHE_DIR]
    own.append(os.path.dirname(database))

    for mount in mounts:
        if (
            mount.kind in NO_DISK
            or mount.is_read_only
            or mount.device in known
            or any(is_in(mount.point, path) or is_in(path, mount.point) for path in own)
        ):
            continue

        look = look_at(mount.point, [], is_main)

        # it's a disk, even if Frigate isn't allowed to write to it yet
        if look.space and look.problem in (None, Problem.not_allowed):
            known.add(mount.device)
            yield mount.point, look.space


def is_same_folder(path: str) -> bool:
    """Whether a file on the second disk shows up on the first one, too.

    A storage pool can show the same files in several places. Then the "original"
    of a recording is the copy, and must not be deleted.
    """
    name = f".{secrets.token_hex(8)}"
    probe = os.path.join(path, RECORDINGS, name)

    # nobody has asked for this name before, so no network drive can say from
    # memory that it isn't there
    with open(probe, "x"):
        pass

    try:
        return os.path.exists(os.path.join(recordings_folder(), name))
    finally:
        os.unlink(probe)


def read_marker(folder: str) -> str | None:
    """The id in the marker. "" if it's damaged, None if there is none."""
    try:
        with open(os.path.join(folder, MARKER)) as file:
            text = file.read(2000)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except UnicodeDecodeError:
        return ""

    found = re.search(r"^id: (\w+)\s*$", text, re.MULTILINE)
    return found[1] if found else ""


def write_marker(path: str) -> str:
    """Make the folder for recordings ready, and return the id in its marker."""
    id = secrets.token_hex(8)
    folder = os.path.join(path, RECORDINGS)
    marker = os.path.join(folder, MARKER)
    temporary = f"{marker}.new"

    os.makedirs(folder, exist_ok=True)
    chown_to_runtime(folder)

    with open(temporary, "w") as file:
        file.write(MARKER_TEXT.format(id=id))
        file.flush()
        os.fsync(file.fileno())

    chown_to_runtime(temporary)
    os.replace(temporary, marker)
    return id
