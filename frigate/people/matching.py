"""Compares what people look like, to find out who somebody is.

Others have calculated numbers for faces and clothes, which point in a similar direction
if it's the same person. Their likeness is the cosine of the angle between them: 1 if
they are the same, and around 0 if they have nothing in common.

A face tells who somebody is. Clothes only do so for some hours, and others may wear the
same, so they are never more than a hint.
"""

import os
from collections.abc import Iterable, Sequence
from enum import StrEnum
from functools import lru_cache
from typing import NamedTuple

import numpy as np

from frigate.people.store import CLOTHES_LENGTH, FACE_LENGTH, NO_FACES, Looks

# In pixels. Among smaller faces, strangers are similar ten times as often
MIN_FACE_WIDTH = 18.0
# The more the model can make out in a face, the longer are its numbers, if they are seen
# as an arrow. In the dark, in blurred pictures and from behind it's below the first one,
# where hardly anybody can be recognized
FACE_LENGTHS = (8.0, 12.0)

# pictures with less in common show different people
SAME_CLOTHES = 0.45

# To the model, some faces look like many others, above all those of small children: one
# of 22 would be taken for another one. So they have to be more similar than others, by
# as much as they are above this limit. The file has 64 usual faces, each of which is the
# average of at least 88 people. They are from the first part of FairFace, and in a third
# of the photos, they were made to look like in those of cameras
USUAL_FACES = os.path.join(os.path.dirname(__file__), "usual_faces.npy")
USUAL = 0.44

# One of 76,000 strangers is this similar to somebody, or one of 11,500 of the same sex
# and origin. Among children up to 2 years, it's one of 1,200. That was measured with the
# other part of FairFace, photos of 7,700 people that were made as small, dark, and
# blurred as the pictures of cameras
SURE_FACE = 0.48
# with several pictures, strangers are this similar just as rarely
SURE_FACES = 0.44
# one of 600 strangers of the same sex and origin is
LIKELY_FACE = 0.38
# others have to be less similar by this much
FACE_AHEAD = 0.08
# with a face that's like this and the same clothes, it's certain as well
BOTH_FACE = 0.38
BOTH_CLOTHES = 0.55

LIKELY_CLOTHES = 0.5
CLOTHES_AHEAD = 0.08
COMPARED_CLOTHES = 2
# until then, people usually wear the same, in seconds
SAME_DAY = 12 * 60 * 60

# Everybody is compared with everybody to find those who are the same, so it takes more
SAME_PERSON_FACE = 0.5
SAME_PERSON_CLOTHES = 0.6

# if there's nothing to compare. Real ones are never that low
UNKNOWN = -1.0

# A picture of somebody else by mistake is unlike all others of that person
MIN_OWN_FACES = 4
MIN_OWN_LIKENESS = 0.2


class By(StrEnum):
    """What gives somebody away."""

    FACE = "face"
    CLOTHES = "clothes"


class Face(NamedTuple):
    """A face in a picture."""

    # as they come from the model
    numbers: np.ndarray
    # in pixels
    width: float

    @property
    def quality(self) -> float:
        """How much can be told from it, from 0 for nothing to 1."""
        if self.width < MIN_FACE_WIDTH:
            return 0.0

        low, high = FACE_LENGTHS
        length = float(np.linalg.norm(self.numbers))
        return min(max((length - low) / (high - low), 0.0), 1.0)


class Description(NamedTuple):
    """What somebody looks like in one picture."""

    clothes: np.ndarray | None
    face: Face | None


class Guess(NamedTuple):
    """Who somebody may be."""

    # the id of a KnownName
    person: int
    by: By
    likeness: float
    is_sure: bool


def combine(id: str, time: float, descriptions: Iterable[Description]) -> Looks:
    """Combine what several pictures of the same person show.

    Args:
        id: The tracked object
        time: When it came
        descriptions: What they look like in each picture

    Returns:
        What's known about them now
    """
    dressed = []
    faces = []

    for clothes, face in descriptions:
        if clothes is not None:
            dressed.append(_normal(clothes))

        # which clothes are worn by whoever has this face
        if face is not None and face.quality > 0:
            faces.append((len(dressed) - 1 if clothes is not None else None, face))

    outfit = None

    if dressed:
        numbers = np.stack(dressed)
        alike = numbers @ numbers.T
        # somebody else may have been close by
        is_same = alike[alike.sum(axis=1).argmax()] >= SAME_CLOTHES
        outfit = _normal(numbers[is_same].mean(axis=0))
        faces = [(i, face) for i, face in faces if i is None or is_same[i]]

    seen = sorted((face for _, face in faces), key=lambda face: -face.quality)
    return Looks(
        id,
        time,
        np.stack([_normal(face.numbers) for face in seen]) if seen else NO_FACES,
        np.array([face.quality for face in seen], np.float32),
        outfit,
    )


def are_others(looks: Looks, former: Looks) -> bool:
    """Tell whether somebody else was described before by mistake.

    Args:
        looks: What's known about a sighting now
        former: What was known about the same sighting before
    """
    return (
        looks.clothes is not None
        and former.clothes is not None
        and float(looks.clothes @ former.clothes) < SAME_CLOTHES
    )


def add(looks: Looks, former: Looks) -> Looks:
    """Add what was known about the same sighting before."""
    quality = np.concatenate([looks.quality, former.quality])
    order = np.argsort(-quality, kind="stable")
    return looks._replace(
        faces=np.concatenate([looks.faces, former.faces])[order],
        quality=quality[order],
        clothes=former.clothes if looks.clothes is None else looks.clothes,
        ruled_out=former.ruled_out,
    )


def _normal(numbers: np.ndarray) -> np.ndarray:
    values = numbers.astype(np.float32)
    normal: np.ndarray = values / max(float(np.linalg.norm(values)), 1e-6)
    return normal


class Acquaintances:
    """Everybody who has a name, with what they have looked like at different times."""

    def __init__(self, known: Sequence[Looks], mistaken: Sequence[Looks]) -> None:
        """Learn what everybody looks like.

        Args:
            known: Those whose name is known
            mistaken: Those of whom somebody has said that they are not who it seems
        """
        self.people = sorted(
            {looks.person for looks in known if looks.person is not None}
        )
        self.mistaken = mistaken
        # names that were given by themselves could be wrong, so nobody learns from them
        self.faces = [
            _leave_out_others(
                [
                    looks.faces
                    for looks in known
                    if looks.person == person and looks.is_certain
                ]
            )
            for person in self.people
        ]
        self.dressed = [looks for looks in known if looks.clothes is not None]
        self.clothes = _stack_clothes(self.dressed)

    @property
    def have_faces(self) -> bool:
        """Whether anybody can be recognized for sure."""
        return any(len(faces) for faces in self.faces)

    def recognize(self, people: Sequence[Looks]) -> list[Guess | None]:
        """Find out who some people are.

        Args:
            people: What each of them looks like

        Returns:
            Who each one may be, or None if nobody is similar enough
        """
        if not people or not self.people:
            return [None] * len(people)

        by_face = self._compare_faces(people)
        by_clothes = self._compare_clothes(people)
        guesses: list[Guess | None] = [None] * len(people)
        is_possible = (by_face.max(axis=1) >= LIKELY_FACE) | (
            by_clothes.max(axis=1) >= LIKELY_CLOTHES
        )

        for i in np.flatnonzero(is_possible).tolist():
            guesses[i] = self._judge(len(people[i].faces), by_face[i], by_clothes[i])

        return guesses

    def _judge(
        self, faces: int, by_face: np.ndarray, by_clothes: np.ndarray
    ) -> Guess | None:
        """Decide who somebody may be, by how similar everybody is to them."""
        column, likeness = _find_best(by_face, FACE_AHEAD)

        if likeness >= LIKELY_FACE:
            is_sure = likeness >= (SURE_FACES if faces > 1 else SURE_FACE) or (
                likeness >= BOTH_FACE and by_clothes[column] >= BOTH_CLOTHES
            )
            return Guess(self.people[column], By.FACE, likeness, bool(is_sure))

        column, likeness = _find_best(by_clothes, CLOTHES_AHEAD)

        # the same clothes don't count for anybody with another face
        if likeness < LIKELY_CLOTHES or UNKNOWN < by_face[column] < MIN_OWN_LIKENESS:
            return None

        return Guess(self.people[column], By.CLOTHES, likeness, False)

    def _compare_faces(self, people: Sequence[Looks]) -> np.ndarray:
        """Tell how similar the face of each one is to that of everybody with a name."""
        likeness = np.full((len(people), len(self.people)), UNKNOWN, np.float32)
        faces = _stack_faces(people)

        for column, person in enumerate(self.people):
            others = self.faces[column]

            if not len(others):
                continue

            likeness[:, column] = compare_faces(faces, others)
            mistaken = [
                looks.faces for looks in self.mistaken if person in looks.ruled_out
            ]

            if sum(map(len, mistaken)):
                # that's one of those who were mistaken for them before
                alike = _find_most_alike(faces, np.concatenate(mistaken))
                is_other = _combine_pictures(faces, alike) > likeness[:, column]
                likeness[is_other, column] = 0

        return self._leave_out_ruled_out(likeness, people)

    def _compare_clothes(self, people: Sequence[Looks]) -> np.ndarray:
        """Tell how similar the clothes of each one are to what others wore that day."""
        likeness = np.full((len(people), len(self.people)), UNKNOWN, np.float32)

        if not self.dressed:
            return likeness

        clothes = _stack_clothes(people)
        times = np.array([looks.time for looks in people])
        alike = clothes @ self.clothes.T
        alike[~_are_near(times, [looks.time for looks in self.dressed])] = UNKNOWN
        # those whose clothes nobody has seen
        alike[~clothes.any(axis=1)] = UNKNOWN
        wearers = np.array([looks.person for looks in self.dressed])

        for column, person in enumerate(self.people):
            if (wearers == person).any():
                likeness[:, column] = _mean_of_best(
                    alike[:, wearers == person], COMPARED_CLOTHES
                )

        for other in self.mistaken:
            if other.clothes is None:
                continue

            same = clothes @ other.clothes
            same[~_are_near(times, [other.time])[:, 0]] = UNKNOWN

            for column, person in enumerate(self.people):
                if person in other.ruled_out:
                    likeness[same > likeness[:, column], column] = UNKNOWN

        return self._leave_out_ruled_out(likeness, people)

    def _leave_out_ruled_out(
        self, likeness: np.ndarray, people: Sequence[Looks]
    ) -> np.ndarray:
        """Leave out those of whom somebody has said that it isn't them."""
        for row, looks in enumerate(people):
            for person in looks.ruled_out:
                if person in self.people:
                    likeness[row, self.people.index(person)] = UNKNOWN

        return likeness


def compare_faces(faces: np.ndarray, others: np.ndarray) -> np.ndarray:
    """Tell how similar the faces of some people are to those of somebody else.

    Args:
        faces: The faces of each of them, where missing ones are 0
        others: All faces of the other one

    Returns:
        Their likeness, up to 1, or UNKNOWN for those without a face
    """
    pictures = faces.reshape(-1, FACE_LENGTH)
    # some of many pictures are always similar by chance, which their average isn't
    average = pictures @ _normal(others.mean(axis=0))
    average -= (_find_usual(pictures) + _find_usual(others).mean()) / 2
    alike = _find_most_alike(faces, others)
    return _combine_pictures(faces, (alike + average) / 2)


def _find_most_alike(faces: np.ndarray, others: np.ndarray) -> np.ndarray:
    """Tell for each picture of some people how similar the best one of others is."""
    pictures = faces.reshape(-1, FACE_LENGTH)
    alike = pictures @ others.T - _find_usual(others) / 2
    best: np.ndarray = alike.max(axis=1) - _find_usual(pictures) / 2
    return best


def _find_usual(faces: np.ndarray) -> np.ndarray:
    """Tell for each face how much of a likeness is only because it's a usual one.

    That's nothing for most grown-ups.
    """
    alike = (faces @ _load_usual_faces().T).max(axis=-1)
    usual: np.ndarray = np.maximum(alike - USUAL, 0)
    return usual


@lru_cache(maxsize=1)
def _load_usual_faces() -> np.ndarray:
    faces: np.ndarray = np.load(USUAL_FACES).astype(np.float32)
    return faces.reshape(-1, FACE_LENGTH)


def _combine_pictures(faces: np.ndarray, likeness: np.ndarray) -> np.ndarray:
    """Get the likeness of each one from that of their pictures."""
    alike = likeness.reshape(len(faces), -1).copy()
    alike[~faces.any(axis=2)] = UNKNOWN
    # some pictures are always worse than others
    return _mean_of_best(alike, 2)


def _mean_of_best(likeness: np.ndarray, count: int) -> np.ndarray:
    """Get the mean of the best ones in each row, or of fewer if others are unknown."""
    count = min(count, likeness.shape[1])
    best = np.partition(likeness, -count, axis=1)[:, -count:]
    is_known = best > UNKNOWN
    known = is_known.sum(axis=1)
    mean: np.ndarray = np.where(is_known, best, 0).sum(axis=1) / np.maximum(known, 1)
    mean[known == 0] = UNKNOWN
    return mean


def _stack_faces(people: Sequence[Looks]) -> np.ndarray:
    count = max((len(looks.faces) for looks in people), default=0)
    faces = np.zeros((len(people), max(count, 1), FACE_LENGTH), np.float32)

    for row, looks in zip(faces, people):
        row[: len(looks.faces)] = looks.faces

    return faces


def _stack_clothes(people: Sequence[Looks]) -> np.ndarray:
    clothes = np.zeros((len(people), CLOTHES_LENGTH), np.float32)

    for row, looks in zip(clothes, people):
        if looks.clothes is not None:
            row[:] = looks.clothes

    return clothes


def _are_near(times: np.ndarray, others: Sequence[float]) -> np.ndarray:
    """Tell for each two of them whether people probably still wear the same."""
    are_near: np.ndarray = abs(times[:, None] - np.array(others)) <= SAME_DAY
    return are_near


def _find_best(likeness: np.ndarray, ahead: float) -> tuple[int, float]:
    """Find the one who is the most similar, if others clearly are less.

    Returns:
        The number of the best one, and their likeness, which is UNKNOWN if somebody
        else is almost as similar
    """
    first = int(likeness.argmax())
    best = float(likeness[first])

    if len(likeness) > 1 and best - float(np.partition(likeness, -2)[-2]) < ahead:
        return first, UNKNOWN

    return first, best


def _leave_out_others(faces: Sequence[np.ndarray]) -> np.ndarray:
    """Leave out what was probably somebody else, who has got the name by mistake."""
    own = np.concatenate([NO_FACES, *faces])

    if len(own) < MIN_OWN_FACES:
        return own

    alike = own @ own.T
    np.fill_diagonal(alike, np.nan)
    kept: np.ndarray = own[np.nanmedian(alike, axis=1) >= MIN_OWN_LIKENESS]
    return kept


def group(people: Sequence[Looks]) -> list[list[str]]:
    """Find out which of those without a name are the same person.

    Args:
        people: What each of them looks like

    Returns:
        The tracked objects of each person who was seen more than once, the most
        frequent one first. The first one of each is the most similar to all others
    """
    are_same = _compare_all(people)
    left = np.ones(len(people), bool)
    groups = []

    while left.any():
        counts = np.where(left, (are_same & left).sum(axis=1), 0)
        first = int(counts.argmax())

        if counts[first] < 2:
            break

        # They are all like this one. Others that are only like one of them don't count,
        # as they could be somebody else after a few steps
        same = are_same[first] & left
        left &= ~same
        same[first] = False
        groups.append([people[i].id for i in (first, *np.flatnonzero(same))])

    return groups


def _compare_all(people: Sequence[Looks]) -> np.ndarray:
    """Tell for each two of them whether they are the same person."""
    faces = np.zeros((len(people), FACE_LENGTH), np.float32)
    usual = np.zeros(len(people), np.float32)

    for i, looks in enumerate(people):
        if len(looks.faces):
            faces[i] = _normal(looks.quality @ looks.faces)
            usual[i] = _find_usual(looks.faces).mean()

    has_face = faces.any(axis=1)
    alike = faces @ faces.T - (usual[:, None] + usual) / 2
    # two faces that don't fit together count more than any clothes
    are_others = has_face[:, None] & has_face & (alike < MIN_OWN_LIKENESS)
    clothes = _stack_clothes(people)
    times = [looks.time for looks in people]
    are_same: np.ndarray = (alike >= SAME_PERSON_FACE) | (
        (clothes @ clothes.T >= SAME_PERSON_CLOTHES)
        & _are_near(np.array(times), times)
        & ~are_others
    )
    np.fill_diagonal(are_same, True)
    return are_same
