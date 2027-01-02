"""Compares what people look like, to find out who somebody is.

Others have calculated numbers for faces and clothes, which point in a similar direction
if it's the same person. Their likeness is the cosine of the angle between them: 1 if
they are the same, and around 0 if they have nothing in common.

A face tells who somebody is. Clothes only do so for some hours, and others may wear the
same, so they are never more than a hint.
"""

import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from typing import NamedTuple

import numpy as np

from frigate.people.store import (
    CLOTHES_LENGTH,
    NO_FACES,
    NO_PLACES,
    PLACE_LENGTH,
    Looks,
    Stage,
)

# In pixels. Among smaller faces, strangers are similar ten times as often
MIN_FACE_WIDTH = 18.0
# The more the model can make out in a face, the longer are its numbers, if they are seen
# as an arrow. In the dark, in blurred pictures and from behind it's below the first one,
# where hardly anybody can be recognized
FACE_LENGTHS = (8.0, 12.0)

# pictures with less in common show different people
SAME_CLOTHES = 0.45
# The picture that's saved of everybody is small and often blurred, so it takes less.
# Among 5 pictures of the recordings, the best one is this similar for 94 to 100 of 100
# people who are at least 40 pixels tall in it. If they only show others, it's 2 of 100
SAVED_CLOTHES = 0.35
# With less in common, it's somebody else for sure: at most 2 of 100 who are the same are
# below that, but 3 of 4 others
OTHER_CLOTHES = 0.2

# To the model, some faces look like many others: blurred and dark ones, those of small
# children, or with sunglasses. So it doesn't matter how similar two faces are, but how
# much more that is than what each of them has in common with usual ones. This file has
# 846 of these, each of which is the average of 8 people or more. They are from the first
# part of FairFace, and most photos were made as small, dark, and blurred as in cameras
USUAL_FACES = os.path.join(os.path.dirname(__file__), "usual_faces.npy")
# a face is compared with this share of them, those that it's similar to
NEAREST = 0.1
# To faces that can be seen well, they have this likeness, with this standard deviation.
# All others are brought to the same scale
USUAL_LIKENESS = 0.19
USUAL_SPREAD = 0.04

# If hardly anything can be seen of two faces, they are still too similar. So this is
# taken off, the more the further both are below the limit
CLEAR_DETAIL = 0.22
BLUR = 0.56

# By daylight, one of 95,000 strangers is this similar to somebody if there's one picture
# of both, and one of 22,000 with four of each. At night, it's one of 95,000 and 12,000.
# Among people in the same photo, it's one of 500: families, teams, and twins. In return,
# the same person is found in another photo in 46 and 79 of 100 cases by daylight, and in
# 8 and 33 at night. That was measured with photos of crowds, and of people of whom there
# are two, after they were made as small, dark, and blurred as the pictures of cameras
SURE_FACE = 0.52
# That's one of 800 strangers by daylight, so somebody has to be asked
LIKELY_FACE = 0.4
# others have to be less similar by this much
FACE_AHEAD = 0.08
# with a face that's likely theirs and the same clothes, it's certain as well
BOTH_CLOTHES = 0.55
# With less in common than this, clothes speak against it: that's the case for 94 of 100
# strangers, but for at most 7 of 100 who were seen in the same ones that day, and for
# 25 if one of the cameras uses night vision. Then the face has to be as similar as that
# of one of 2,800 among people in the same photo
ENTIRELY_OTHER_CLOTHES = 0.25
SURE_FACE_IN_OTHER_CLOTHES = 0.6

# Somebody is a stranger if they look less like everybody with a name, but only if at least
# one face could be seen well enough, which is this quality. If five people have a name, with
# four pictures each, that's wrong for 3 to 4 of 100 visits of theirs in other photos, and for
# none of 780 in street videos. Of the strangers whose face is that good, 73 to 86 of 100 are
# noticed, but at least a third of all faces aren't
STRANGE_FACE = 0.3
CLEAR_FACE = 0.5

LIKELY_CLOTHES = 0.5
CLOTHES_AHEAD = 0.08
COMPARED_CLOTHES = 2
# until then, people usually wear the same, in seconds
SAME_DAY = 12 * 60 * 60

# Everybody is compared with everybody to find those who are the same, so it takes more:
# by daylight, only one of 80,000 strangers is that similar
SAME_PERSON_FACE = 0.55
SAME_PERSON_CLOTHES = 0.6

# if there's nothing to compare. Real ones are never that low
UNKNOWN = -1.0

# with less in common, it's somebody else for sure
MIN_OWN_LIKENESS = 0.15
# so many faces show whether one of them is somebody else's by mistake
MIN_OWN_FACES = 4
# more of somebody don't help, and would only take longer
MAX_OWN_FACES = 100

# Whoever walks past a poster with their back to the camera seems to have its face. But
# that stays where it is. Two faces are at the same place if they share this much, and
# their people aren't if both sides have moved by more than this, in times of the width
# of the face
SAME_PLACE = 0.7
ELSEWHERE = 0.5

# When they are stored, numbers lose some digits. Apart from that, only those of the same
# picture are the same. On a poster, another picture may have the same face as well, but
# whoever walks past is somewhere else in it
SAME_PICTURE = 0.9999
SAME_DIGITS = 0.001

# comparing more at once would need a lot of memory
MAX_PEOPLE_AT_ONCE = 250
MAX_PAIRS_AT_ONCE = 20_000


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
    # how much of it can be seen, see measure_detail in modal_gpu/people.py
    detail: float
    # where it and whoever has it are, see Looks
    place: tuple[float, float, float, float, float, float]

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


def combine(
    id: str,
    time: float,
    descriptions: Iterable[Description],
    saved: np.ndarray | None = None,
) -> Looks:
    """Combine what several pictures of the same person show.

    Args:
        id: The tracked object
        time: When it came
        descriptions: What they look like in each picture
        saved: The clothes in the picture that's saved of them. A tracked object may go
            over from one person to another, but whoever is in that picture is the one
            it's about. None if the other pictures have to decide

    Returns:
        What's known about them now
    """
    dressed = []
    faces = []

    for clothes, face in descriptions:
        if clothes is not None:
            dressed.append(_normal(clothes))

        if clothes is None and saved is not None:
            # nobody can tell whether that's them
            continue

        # which clothes are worn by whoever has this face
        if face is not None and face.quality > 0:
            faces.append((len(dressed) - 1 if clothes is not None else None, face))

    outfit = None if saved is None else _normal(saved)

    if dressed:
        numbers = np.stack(dressed)
        alike = numbers @ numbers.T

        if outfit is None:
            # somebody else may have been close by
            is_same = alike[alike.sum(axis=1).argmax()] >= SAME_CLOTHES
        else:
            likeness = numbers @ outfit
            best = likeness.argmax()
            is_same = (alike[best] >= SAME_CLOTHES) & (likeness[best] >= SAVED_CLOTHES)

        if is_same.any():
            outfit = _normal(numbers[is_same].mean(axis=0))

        faces = [(i, face) for i, face in faces if i is None or is_same[i]]

    seen = sorted((face for _, face in faces), key=lambda face: -face.quality)
    looks = Looks(
        id,
        time,
        np.stack([_normal(face.numbers) for face in seen]) if seen else NO_FACES,
        np.array([face.quality for face in seen], np.float32),
        np.array([face.detail for face in seen], np.float32),
        np.array([face.place for face in seen], np.float32).reshape(-1, PLACE_LENGTH),
        outfit,
    )
    return _leave_out_pictures(looks)


def compare_clothes(looks: Looks, former: Looks) -> float | None:
    """Tell how similar the clothes of two are, or None if nobody has seen them."""
    if looks.clothes is None or former.clothes is None:
        return None

    return float(looks.clothes @ former.clothes)


def are_others(looks: Looks, former: Looks) -> bool:
    """Tell whether somebody else was described before by mistake.

    Args:
        looks: What's known about a sighting now
        former: What was known about the same sighting before
    """
    likeness = compare_clothes(looks, former)
    # live, everybody is seen from close up
    is_live = looks.stage == former.stage == Stage.NOTHING
    return likeness is not None and likeness < (
        SAME_CLOTHES if is_live else SAVED_CLOTHES
    )


def find_alike(looks: Looks, others: Iterable[Looks], least: float) -> Looks | None:
    """Find out which of these wears the same, or None if nobody does.

    Args:
        looks: Who to look for
        others: Those who were seen at about the same time
        least: How similar their clothes have to be
    """
    rated = [(compare_clothes(looks, other), other) for other in others]
    alike = [
        (rate, other) for rate, other in rated if rate is not None and rate >= least
    ]
    return max(alike, key=lambda item: item[0])[1] if alike else None


def add(looks: Looks, former: Looks) -> Looks:
    """Add what was known about the same sighting before."""
    # A device tells all of them again with each new one, but the same picture proves
    # nothing twice
    moved = np.abs(former.places[:, None] - looks.places).max(axis=2)
    are_known = (former.faces @ looks.faces.T >= SAME_PICTURE) & (moved < SAME_DIGITS)
    former = _pick_faces(former, ~are_known.any(axis=1))

    both = looks._replace(
        faces=np.concatenate([looks.faces, former.faces]),
        quality=np.concatenate([looks.quality, former.quality]),
        detail=np.concatenate([looks.detail, former.detail]),
        places=np.concatenate([looks.places, former.places]),
        clothes=former.clothes if looks.clothes is None else looks.clothes,
        ruled_out=looks.ruled_out | former.ruled_out,
    )
    best_first = np.argsort(-both.quality, kind="stable")
    return _leave_out_pictures(_pick_faces(both, best_first))


def _pick_faces(looks: Looks, which: np.ndarray) -> Looks:
    """Leave out all other faces."""
    return looks._replace(
        faces=looks.faces[which],
        quality=looks.quality[which],
        detail=looks.detail[which],
        places=looks.places[which],
    )


def _leave_out_pictures(looks: Looks) -> Looks:
    """Leave out faces that somebody has only walked past, for example on a poster."""
    are_pictures = _are_pictures(looks.places[:, None], looks.places).any(axis=1)
    return _pick_faces(looks, ~are_pictures)


def _are_pictures(places: np.ndarray, others: np.ndarray) -> np.ndarray:
    """Tell whether faces stay where they are, while their people are somewhere else.

    Args:
        places: Where each face and whoever has it are, see Looks
        others: Where the face is that each one is compared with
    """
    start = np.maximum(places[..., :2], others[..., :2])
    end = np.minimum(places[..., 2:4], others[..., 2:4])
    shared = np.maximum(end - start, 0).prod(axis=-1)
    sizes = [(p[..., 2:4] - p[..., :2]).prod(axis=-1) for p in (places, others)]
    at_same_place = shared > SAME_PLACE * (sum(sizes) - shared)

    # on both sides, or somebody has only raised an arm
    moved = places[..., 4:] - others[..., 4:]
    away = np.abs(moved).min(axis=-1) * (moved.prod(axis=-1) > 0)
    elsewhere = away > ELSEWHERE * (places[..., 2] - places[..., 0])
    are_pictures: np.ndarray = at_same_place & elsewhere
    return are_pictures


def _normal(numbers: np.ndarray) -> np.ndarray:
    values = numbers.astype(np.float32)
    normal: np.ndarray = values / max(float(np.linalg.norm(values)), 1e-6)
    return normal


@dataclass(frozen=True)
class Faces:
    """Some faces that are ready to be compared with others."""

    # one row for each
    numbers: np.ndarray
    # What brings the cosine between two of them to the same scale as for all others. For
    # both, it's half of the way there
    scale: np.ndarray
    offset: np.ndarray
    # how much of a likeness with one like that is only because little can be seen
    blur: np.ndarray
    # where they were, see Looks. That's unknown for the average of several ones
    places: np.ndarray

    @classmethod
    def of(cls, people: Iterable[Looks], at_most: int | None = None) -> "Faces":
        """Get the faces of some people, one after the other.

        Args:
            people: What each of them looks like
            at_most: Only get so many, the best ones of as many of them as possible
        """
        seen = [looks for looks in people if len(looks.faces)]
        numbers = np.concatenate([NO_FACES, *(looks.faces for looks in seen)])
        detail = np.concatenate([np.zeros(0), *(looks.detail for looks in seen)])
        places = np.concatenate([NO_PLACES, *(looks.places for looks in seen)])

        if at_most is not None and len(numbers) > at_most:
            ranks = np.concatenate([np.arange(len(looks.faces)) for looks in seen])
            best = np.argsort(ranks, kind="stable")[:at_most]
            numbers, detail, places = numbers[best], detail[best], places[best]

        return cls.with_numbers(numbers, _measure_blur(detail), places)

    @classmethod
    def with_numbers(
        cls, numbers: np.ndarray, blur: np.ndarray, places: np.ndarray | None = None
    ) -> "Faces":
        """Get faces with these numbers, one in each row."""
        usual_faces = _load_usual_faces()
        count = round(NEAREST * len(usual_faces))
        nearest = np.partition(numbers @ usual_faces.T, -count, axis=1)[:, -count:]
        scale = USUAL_SPREAD / 2 / nearest.std(axis=1)
        offset = USUAL_LIKENESS / 2 - scale * nearest.mean(axis=1)

        if places is None:
            places = np.full((len(numbers), PLACE_LENGTH), np.nan, np.float32)

        return cls(numbers, scale, offset, blur, places)

    def __len__(self) -> int:
        return len(self.numbers)

    def pick(self, which: np.ndarray) -> "Faces":
        """Get some of them."""
        return Faces(
            self.numbers[which],
            self.scale[which],
            self.offset[which],
            self.blur[which],
            self.places[which],
        )

    def compare(self, others: "Faces") -> np.ndarray:
        """Tell how similar each of them, as a row, is to each of the others."""
        likeness: np.ndarray = self.numbers @ others.numbers.T
        likeness *= self.scale[:, None] + others.scale
        likeness += self.offset[:, None] + others.offset
        likeness -= np.minimum(self.blur[:, None], others.blur)
        return likeness

    def compare_pictures(self, others: "Faces") -> np.ndarray:
        """Tell the same, but UNKNOWN for two that show the same poster, for example."""
        likeness = self.compare(others)
        row, column = np.nonzero(likeness >= LIKELY_FACE)
        are_pictures = _are_pictures(self.places[row], others.places[column])
        likeness[row[are_pictures], column[are_pictures]] = UNKNOWN
        return likeness


def _measure_blur(detail: np.ndarray) -> np.ndarray:
    blur: np.ndarray = BLUR * np.maximum(CLEAR_DETAIL - detail, 0).astype(np.float32)
    return blur


@lru_cache(maxsize=1)
def _load_usual_faces() -> np.ndarray:
    faces = np.load(USUAL_FACES).astype(np.float32)
    usual_faces: np.ndarray = faces / np.linalg.norm(faces, axis=1, keepdims=True)
    return usual_faces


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
                Faces.of(
                    (
                        looks
                        for looks in known
                        if looks.person == person and looks.is_certain
                    ),
                    MAX_OWN_FACES,
                )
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
        if not self.people:
            return [None] * len(people)

        guesses = []

        for start in range(0, len(people), MAX_PEOPLE_AT_ONCE):
            guesses += self._recognize(people[start : start + MAX_PEOPLE_AT_ONCE])

        return guesses

    def find_strangers(self, people: Sequence[Looks]) -> list[bool]:
        """Find out who is nobody with a name for sure.

        Args:
            people: What each of them looks like

        Returns:
            For each one, whether their face can be seen well and is somebody else's. If
            nobody can be recognized by their face, nobody is a stranger either
        """
        if not self.have_faces:
            return [False] * len(people)

        are_strangers: list[bool] = []

        for start in range(0, len(people), MAX_PEOPLE_AT_ONCE):
            some = people[start : start + MAX_PEOPLE_AT_ONCE]
            are_clear = [looks.quality.max(initial=0) >= CLEAR_FACE for looks in some]
            are_others = self._compare_faces(some).max(axis=1) < STRANGE_FACE
            # one of the things that somebody with a name wore that day is enough
            clothes = self._compare_clothes(some, compared=1).max(axis=1)
            are_others &= clothes < LIKELY_CLOTHES
            are_strangers += (are_others & are_clear).tolist()

        return are_strangers

    def _recognize(self, people: Sequence[Looks]) -> list[Guess | None]:
        by_face = self._compare_faces(people)
        by_clothes = self._compare_clothes(people)
        guesses: list[Guess | None] = [None] * len(people)
        is_possible = (by_face.max(axis=1) >= LIKELY_FACE) | (
            by_clothes.max(axis=1) >= LIKELY_CLOTHES
        )

        for i in np.flatnonzero(is_possible).tolist():
            guesses[i] = self._judge(by_face[i], by_clothes[i])

        return guesses

    def _judge(self, by_face: np.ndarray, by_clothes: np.ndarray) -> Guess | None:
        """Decide who somebody may be, by how similar everybody is to them."""
        column, likeness = _find_best(by_face, FACE_AHEAD)

        if likeness >= LIKELY_FACE:
            clothes = by_clothes[column]
            needed = (
                SURE_FACE_IN_OTHER_CLOTHES
                if UNKNOWN < clothes < ENTIRELY_OTHER_CLOTHES
                else SURE_FACE
            )
            is_sure = likeness >= needed or clothes >= BOTH_CLOTHES
            return Guess(self.people[column], By.FACE, likeness, bool(is_sure))

        column, likeness = _find_best(by_clothes, CLOTHES_AHEAD)

        # the same clothes don't count for anybody with another face
        if likeness < LIKELY_CLOTHES or UNKNOWN < by_face[column] < MIN_OWN_LIKENESS:
            return None

        return Guess(self.people[column], By.CLOTHES, likeness, False)

    def _compare_faces(self, people: Sequence[Looks]) -> np.ndarray:
        """Tell how similar the face of each one is to that of everybody with a name."""
        likeness = np.full((len(people), len(self.people)), UNKNOWN, np.float32)
        faces = Faces.of(people)

        for column, person in enumerate(self.people):
            if not len(self.faces[column]):
                continue

            alike = _compare_with_all(faces, self.faces[column])
            likeness[:, column] = _combine_pictures(people, alike)
            mistaken = Faces.of(
                looks for looks in self.mistaken if person in looks.ruled_out
            )

            if len(mistaken):
                # that's one of those who were mistaken for them before
                alike = faces.compare_pictures(mistaken).max(axis=1)
                is_other = _combine_pictures(people, alike) > likeness[:, column]
                likeness[is_other, column] = 0

        return self._leave_out_ruled_out(likeness, people)

    def _compare_clothes(
        self, people: Sequence[Looks], compared: int = COMPARED_CLOTHES
    ) -> np.ndarray:
        """Tell how similar the clothes of each one are to what others wore that day.

        Args:
            people: Whose clothes to compare
            compared: How many of those that are the most similar count
        """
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
                    alike[:, wearers == person], compared
                )

        for other in self.mistaken:
            if other.clothes is None:
                continue

            same = clothes @ other.clothes
            same[~_are_near(times, [other.time])[:, 0]] = UNKNOWN

            for column, person in enumerate(self.people):
                if person in other.ruled_out:
                    # that's what somebody wears who was mistaken for them before
                    least = np.maximum(likeness[:, column], LIKELY_CLOTHES)
                    likeness[same > least, column] = 0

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


def _compare_with_all(faces: Faces, others: Faces) -> np.ndarray:
    """Tell how similar each face is to somebody with all of these others."""
    # some of many are always similar by chance, which their average isn't
    combined = Faces.with_numbers(
        _normal(others.numbers.mean(axis=0))[None], others.blur.mean(keepdims=True)
    )
    average = faces.compare(combined)[:, 0]
    alike = faces.compare_pictures(others)
    best = alike.max(axis=1)
    # but that has the numbers of posters as well
    are_pictures = (alike == UNKNOWN).any(axis=1)
    likeness: np.ndarray = np.where(are_pictures, best, (best + average) / 2)
    return likeness


def _combine_pictures(people: Sequence[Looks], likeness: np.ndarray) -> np.ndarray:
    """Get the likeness of each one from that of all their faces, one after the other."""
    counts = np.array([len(looks.faces) for looks in people])
    alike = np.full((len(people), max(counts.max(), 1)), UNKNOWN, np.float32)
    alike[np.arange(alike.shape[1]) < counts[:, None]] = likeness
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


def _leave_out_others(faces: Faces) -> Faces:
    """Leave out what was probably somebody else, who has got the name by mistake."""
    if len(faces) < MIN_OWN_FACES:
        return faces

    alike = faces.compare(faces)
    np.fill_diagonal(alike, np.nan)
    return faces.pick(np.nanmedian(alike, axis=1) >= MIN_OWN_LIKENESS)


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
    # how many of those who are left are like each one
    counts = are_same.sum(axis=1)
    groups = []

    while len(people) and counts.max() >= 2:
        # They are all like this one. Others that are only like one of them don't count,
        # as they could be somebody else after a few steps
        first = int(counts.argmax())
        same = are_same[first] & left
        left &= ~same
        counts -= are_same[:, same].sum(axis=1)
        counts[same] = 0
        same[first] = False
        groups.append([people[i].id for i in (first, *np.flatnonzero(same))])

    return groups


def _compare_all(people: Sequence[Looks]) -> np.ndarray:
    """Tell for each two of them whether they are the same person."""
    alike = np.full((len(people), len(people)), UNKNOWN, np.float32)
    seen = [i for i, looks in enumerate(people) if len(looks.faces)]

    if seen:
        faces, blurs = [], []

        for looks in (people[i] for i in seen):
            # the better one can be made out, the more it counts
            weights = looks.quality / looks.quality.sum()
            faces.append(_normal(weights @ looks.faces))
            blurs.append(weights @ _measure_blur(looks.detail))

        everybody = Faces.with_numbers(np.stack(faces), np.array(blurs, np.float32))
        alike[np.ix_(seen, seen)] = everybody.compare(everybody)
        _forget_pictures(people, alike)

    # two faces that don't fit together count more than any clothes
    are_others = (alike > UNKNOWN) & (alike < MIN_OWN_LIKENESS)
    clothes = _stack_clothes(people)
    times = [looks.time for looks in people]
    are_same: np.ndarray = (alike >= SAME_PERSON_FACE) | (
        (clothes @ clothes.T >= SAME_PERSON_CLOTHES)
        & _are_near(np.array(times), times)
        & ~are_others
    )
    np.fill_diagonal(are_same, True)
    return are_same


def _forget_pictures(people: Sequence[Looks], alike: np.ndarray) -> None:
    """Forget how similar two people are if both have the face of the same poster."""
    count = max(len(looks.faces) for looks in people)
    places = np.full((len(people), count, PLACE_LENGTH), np.nan, np.float32)

    for looks, row in zip(people, places):
        row[: len(looks.places)] = looks.places

    # everybody only has to be compared with those after them
    first, second = np.nonzero(np.triu(alike >= SAME_PERSON_FACE, 1))

    for start in range(0, len(first), MAX_PAIRS_AT_ONCE):
        i, j = (rows[start : start + MAX_PAIRS_AT_ONCE] for rows in (first, second))
        have_same = _are_pictures(places[i][:, :, None], places[j][:, None])
        i, j = (rows[have_same.any(axis=(1, 2))] for rows in (i, j))
        alike[i, j] = alike[j, i] = UNKNOWN
