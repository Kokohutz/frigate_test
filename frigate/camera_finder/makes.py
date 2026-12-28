"""Recognizes the make of a camera, for its usual addresses and names."""

import re
from collections.abc import Iterable

# The keys are those of the web app (CAMERA_BRANDS), which knows the addresses. Several
# makes share them, as one builds the cameras of the other
_BY_NAME = {
    "reolink": r"reolink|\brl[cn]-\d",
    "tplink": r"tp-?link|\btapo\b|\bvigi\b|\btp-ipc\b",
    "axis": r"\baxis\b",
    "foscam": r"foscam",
    "ubiquiti": r"ubiquiti|\bunifi\b|\buvc\b",
    "hikvision": r"hikvision|uniview|annke|\bds-2",
    "dahua": r"dahua|amcrest|empiretech|\bdh-|\bipc-h[df]|\bip\dm-",
}

# What their programs say. It isn't sure, but it saves a guess
_BY_WORDS = {
    "reolink": r"^bc streaming media",
    "tplink": r"^tp-?link",
    "axis": r"^axis_",
    "foscam": r"^foscam",
    "hikvision": r"^hikvision|^ip camera\(\w+\)$",
    "dahua": r"^login to \w+$",
}


def recognize(names: Iterable[str], words: Iterable[str]) -> str | None:
    """Get the make of a camera, None if it isn't clear.

    Args:
        names: What it calls itself
        words: What its programs say
    """
    for texts, makes in ((names, _BY_NAME), (words, _BY_WORDS)):
        text = "\n".join(texts)

        for make, pattern in makes.items():
            if re.search(pattern, text, re.IGNORECASE | re.MULTILINE):
                return make

    return None
