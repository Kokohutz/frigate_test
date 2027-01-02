"""Keeps what pictures and words mean."""

import time
from collections.abc import Mapping

from peewee import SQL, fn

from frigate.models import Event, KnownWords, PictureMeaning
from frigate.pictures.words import simplify

# nobody remembers what they searched for before that, and the model is quick
MAX_WORDS = 500


def keep_meanings(kind: str, meanings: Mapping[str, bytes | None]) -> None:
    """Keep what pictures mean.

    Args:
        kind: The model that has looked at them
        meanings: The ids of tracked objects, and the numbers of their pictures. None if
            a picture can't be opened
    """
    if meanings:
        PictureMeaning.replace_many(
            [
                {"event": id, "kind": kind, "numbers": numbers}
                for id, numbers in meanings.items()
            ]
        ).execute()


def find_words(text: str, kind: str, by_admin: bool = False) -> bytes | None:
    """Get the numbers of words.

    Args:
        text: What somebody searches for
        kind: The model that they have to be from
        by_admin: Whether only the device of an admin can be trusted

    Returns:
        None if nobody has calculated them yet
    """
    known = KnownWords.get_or_none(
        KnownWords.text == simplify(text), KnownWords.kind == kind
    )

    if known is None or (by_admin and not known.by_admin):
        return None

    return bytes(known.numbers)


def keep_words(text: str, kind: str, numbers: bytes, by_admin: bool) -> None:
    """Keep the numbers of words, and forget those that weren't used for the longest time.

    Args:
        text: What somebody searches for
        kind: The model that they are from
        numbers: What it has calculated
        by_admin: Whether that was on the device of an admin
    """
    text = simplify(text)

    # nobody else may change what an admin relies on
    if not by_admin and find_words(text, kind, by_admin=True) is not None:
        return

    KnownWords.replace(
        text=text,
        kind=kind,
        numbers=numbers,
        by_admin=by_admin,
        used_at=time.time(),
    ).execute()
    oldest = (
        KnownWords.select(KnownWords.used_at)
        .order_by(KnownWords.used_at.desc())
        .offset(MAX_WORDS)
        .limit(1)
        .scalar()
    )

    if oldest is not None:
        KnownWords.delete().where(KnownWords.used_at <= oldest).execute()


def note_use(text: str) -> None:
    """Note that somebody still searches for that."""
    KnownWords.update(used_at=time.time()).where(
        KnownWords.text == simplify(text)
    ).execute()


def clean_up() -> None:
    """Forget the pictures of tracked objects that are gone."""
    PictureMeaning.delete().where(
        ~fn.EXISTS(Event.select(SQL("1")).where(Event.id == PictureMeaning.event))
    ).execute()
