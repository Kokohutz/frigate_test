"""Tests for finding out who somebody is by their face and clothes."""

import unittest

import numpy as np

from frigate.people import matching
from frigate.people.matching import (
    Acquaintances,
    By,
    Description,
    Face,
    combine,
    group,
)
from frigate.people.store import CLOTHES_LENGTH, FACE_LENGTH, NO_FACES, Looks

NOON = 1_700_000_000.0
HOUR = 3600.0
DAY = 24 * HOUR

ANNA, BEN = 1, 2


class Maker:
    """Makes numbers that are as similar to others as they should be."""

    def __init__(self) -> None:
        self.random = np.random.default_rng(7)

    def new(self, length: int) -> np.ndarray:
        """Make some that have nothing in common with any others."""
        numbers = self.random.normal(size=length)
        return (numbers / np.linalg.norm(numbers)).astype(np.float32)

    def like(self, numbers: np.ndarray, likeness: float) -> np.ndarray:
        other = self.new(len(numbers))
        other -= (other @ numbers) * numbers
        other /= np.linalg.norm(other)
        return (likeness * numbers + (1 - likeness**2) ** 0.5 * other).astype(
            np.float32
        )


class PeopleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.make = Maker()
        self.anna, self.ben = (self.make.new(FACE_LENGTH) for _ in range(2))
        self.red, self.blue = (self.make.new(CLOTHES_LENGTH) for _ in range(2))
        self.count = 0

    def see(self, face=None, clothes=None, time=NOON, **fields) -> Looks:
        """Somebody with this face, or with several ones."""
        self.count += 1
        faces = (
            NO_FACES
            if face is None
            else np.stack(face)
            if isinstance(face, list)
            else face[None]
        )
        return Looks(
            fields.pop("id", f"seen{self.count}"),
            time,
            faces,
            np.ones(len(faces), np.float32),
            clothes,
            **fields,
        )

    def know(self, person: int, face=None, clothes=None, **fields) -> Looks:
        return self.see(face, clothes, person=person, **{"is_certain": True, **fields})

    def recognize(self, somebody: Looks, known, mistaken=()):
        return Acquaintances(known, mistaken).recognize([somebody])[0]


class TestFaces(PeopleTest):
    def setUp(self) -> None:
        super().setUp()
        self.known = [self.know(ANNA, self.anna), self.know(BEN, self.ben)]

    def test_a_clear_face_tells_who_it_is(self) -> None:
        guess = self.recognize(self.see(self.make.like(self.anna, 0.7)), self.known)

        self.assertEqual((guess.person, guess.by, guess.is_sure), (ANNA, By.FACE, True))
        self.assertAlmostEqual(guess.likeness, 0.7, places=2)

    def test_asks_if_it_is_less_clear(self) -> None:
        guess = self.recognize(self.see(self.make.like(self.anna, 0.42)), self.known)
        self.assertEqual((guess.person, guess.is_sure), (ANNA, False))

    def test_a_stranger_stays_one(self) -> None:
        for likeness in (0.3, 0.0, -0.2):
            stranger = self.see(self.make.like(self.anna, likeness))
            self.assertIsNone(self.recognize(stranger, self.known))

        self.assertIsNone(self.recognize(self.see(), self.known))

    def test_cannot_decide_between_two_who_look_alike(self) -> None:
        twin = self.make.like(self.anna, 0.9)
        known = [self.know(ANNA, self.anna), self.know(BEN, twin)]

        between = self.anna + twin
        between /= np.linalg.norm(between)
        self.assertIsNone(self.recognize(self.see(between), known))

    def test_one_similar_picture_out_of_several_is_not_enough(self) -> None:
        """By chance, a stranger's face is similar to one of somebody's in one of many."""
        faces = [self.make.like(self.anna, 0.8) for _ in range(5)]
        # a bad one of hers
        faces.append(self.make.like(self.anna, 0.4))
        stranger = self.see(self.make.like(faces[-1], 0.55))
        guess = self.recognize(stranger, [self.know(ANNA, faces)])
        self.assertTrue(guess is None or not guess.is_sure, guess)

        # but they really are like most of them
        same = self.see([self.make.like(self.anna, 0.75) for _ in range(3)])
        self.assertTrue(self.recognize(same, [self.know(ANNA, faces)]).is_sure)

    def test_faces_like_many_others_have_to_be_more_similar(self) -> None:
        """To the model, all small children look alike."""
        usual = matching._load_usual_faces()[0]
        self.assertAlmostEqual(float(np.linalg.norm(usual)), 1, places=2)
        child, stranger = (self.make.like(usual, 0.74) for _ in range(2))
        self.assertGreater(float(child @ stranger), matching.SURE_FACE)

        for known in (
            [self.know(ANNA, child)],
            [self.know(ANNA, [child, self.make.like(child, 0.9)])],
        ):
            guess = self.recognize(self.see(stranger), known)
            self.assertTrue(guess is None or not guess.is_sure, guess)
            same = self.recognize(self.see(self.make.like(child, 0.9)), known)
            self.assertEqual((same.person, same.is_sure), (ANNA, True))

        self.assertEqual(group([self.see(child), self.see(stranger)]), [])
        again = self.see(self.make.like(child, 0.9))
        self.assertEqual(len(group([self.see(child), self.see(stranger), again])), 1)

    def test_nobody_learns_from_names_that_were_given_by_a_face(self) -> None:
        known = [
            self.know(ANNA, self.anna),
            self.know(ANNA, self.make.like(self.anna, 0.5), is_certain=False),
        ]
        others = self.make.like(known[1].faces[0], 0.7)
        likeness = Acquaintances(known, []).recognize([self.see(others)])[0]
        self.assertTrue(likeness is None or not likeness.is_sure)

    def test_leaves_out_who_was_named_by_mistake(self) -> None:
        faces = [self.make.like(self.anna, 0.85) for _ in range(5)]
        # somebody has selected Ben together with Anna
        known = [self.know(ANNA, face) for face in [*faces, self.ben]]
        self.assertIsNone(self.recognize(self.see(self.ben), known))
        self.assertTrue(self.recognize(self.see(self.anna), known).is_sure)

    def test_accepts_a_no(self) -> None:
        stranger = self.make.like(self.anna, 0.6)
        self.assertTrue(self.recognize(self.see(stranger), self.known).is_sure)

        # that one was ruled out
        no = self.see(stranger, ruled_out=frozenset({ANNA}))
        self.assertIsNone(self.recognize(no, self.known, [no]))
        # and the next picture of the same stranger too
        again = self.see(self.make.like(stranger, 0.8))
        self.assertIsNone(self.recognize(again, self.known, [no]))
        # it's still her who is more like herself
        anna = self.see(self.make.like(self.anna, 0.8))
        self.assertEqual(self.recognize(anna, self.known, [no]).person, ANNA)
        # Ben has nothing to do with that
        ben = self.see(self.make.like(self.ben, 0.8))
        self.assertEqual(self.recognize(ben, self.known, [no]).person, BEN)


class TestClothes(PeopleTest):
    def setUp(self) -> None:
        super().setUp()
        self.known = [
            self.know(ANNA, self.anna, self.red),
            self.know(BEN, self.ben, self.blue),
        ]

    def test_the_same_clothes_are_only_a_hint(self) -> None:
        guess = self.recognize(
            self.see(clothes=self.make.like(self.red, 0.95)), self.known
        )
        self.assertEqual(
            (guess.person, guess.by, guess.is_sure), (ANNA, By.CLOTHES, False)
        )

    def test_the_next_day_they_mean_nothing(self) -> None:
        self.assertIsNone(
            self.recognize(self.see(clothes=self.red, time=NOON + DAY), self.known)
        )
        self.assertIsNotNone(
            self.recognize(self.see(clothes=self.red, time=NOON - 5 * HOUR), self.known)
        )

    def test_another_face_counts_more(self) -> None:
        stranger = self.see(self.make.new(FACE_LENGTH), self.red)
        self.assertLess(float(stranger.faces[0] @ self.anna), 0.2)
        self.assertIsNone(self.recognize(stranger, self.known))

    def test_together_with_a_similar_face_they_are_enough(self) -> None:
        face = self.make.like(self.anna, 0.42)
        same = self.see(face, self.make.like(self.red, 0.8))
        self.assertTrue(self.recognize(same, self.known).is_sure)

        for clothes, time in ((self.blue, NOON), (self.red, NOON + DAY), (None, NOON)):
            guess = self.recognize(self.see(face, clothes, time=time), self.known)
            self.assertEqual((guess.person, guess.is_sure), (ANNA, False))

    def test_accepts_a_no(self) -> None:
        worker = self.make.like(self.red, 0.7)
        no = self.see(clothes=worker, ruled_out=frozenset({ANNA}))
        self.assertIsNone(self.recognize(no, self.known, [no]))
        again = self.see(clothes=self.make.like(worker, 0.95), time=NOON + HOUR)
        self.assertIsNone(self.recognize(again, self.known, [no]))
        # she wears it herself
        anna = self.see(clothes=self.make.like(self.red, 0.95))
        self.assertEqual(self.recognize(anna, self.known, [no]).person, ANNA)

    def test_many_at_once_are_the_same_as_one_after_the_other(self) -> None:
        looks = [
            self.see(
                None
                if i % 5 == 0
                else [
                    self.make.like(face, likeness)
                    for likeness in (0.3 + 0.1 * (i % 6), 0.6)[: 1 + i % 2]
                ],
                None if i % 4 == 0 else self.make.like(clothes, 0.3 + 0.12 * (i % 6)),
                time=NOON + i * HOUR,
                ruled_out=frozenset({ANNA} if i % 7 == 0 else ()),
            )
            for i in range(60)
            for face, clothes in ((self.anna, self.red), (self.ben, self.blue))
        ]
        acquaintances = Acquaintances(
            self.known, [looks for looks in looks if looks.ruled_out]
        )
        together = acquaintances.recognize(looks)
        alone = [acquaintances.recognize([one])[0] for one in looks]

        for one, other in zip(together, alone):
            self.assertEqual(one and one[:2], other and other[:2])
            self.assertAlmostEqual(one[2] if one else 0, other[2] if other else 0, 4)

        self.assertGreater(len({guess and guess[:2] for guess in together}), 3)

    def test_without_anybody_to_compare_with(self) -> None:
        looks = [self.see(self.anna, self.red), self.see()]
        self.assertEqual(Acquaintances([], []).recognize(looks), [None, None])
        self.assertEqual(Acquaintances(self.known, []).recognize([]), [])
        self.assertFalse(Acquaintances([], []).have_faces)
        # one whom nobody has seen from the front yet
        dressed = Acquaintances([self.know(ANNA, clothes=self.red)], [])
        self.assertFalse(dressed.have_faces)
        self.assertEqual(dressed.recognize(looks[:1])[0].by, By.CLOTHES)


class TestCombine(PeopleTest):
    def describe(self, clothes=None, face=None, width=60.0, length=11.0):
        return Description(
            clothes, None if face is None else Face(face * length, width)
        )

    def test_leaves_out_somebody_else_who_was_close_by(self) -> None:
        looks = combine(
            "a",
            NOON,
            [
                self.describe(self.make.like(self.red, 0.8), self.anna),
                self.describe(self.blue, self.ben),
                self.describe(self.make.like(self.red, 0.8)),
                self.describe(self.make.like(self.red, 0.8)),
                self.describe(face=self.make.like(self.anna, 0.7), length=9),
            ],
        )
        self.assertGreater(float(looks.clothes @ self.red), 0.9)
        self.assertAlmostEqual(float(np.linalg.norm(looks.clothes)), 1, places=5)
        self.assertEqual(looks.faces.shape, (2, FACE_LENGTH))
        # the best one is first
        self.assertAlmostEqual(float(looks.faces[0] @ self.anna), 1, places=5)
        self.assertAlmostEqual(float(looks.faces[1] @ self.anna), 0.7, places=2)

    def test_leaves_out_faces_that_nobody_can_tell_apart(self) -> None:
        for bad in ({"width": 15}, {"length": 7.9}):
            looks = combine("a", NOON, [self.describe(face=self.anna, **bad)])
            self.assertEqual(len(looks.faces), 0, bad)

        looks = combine("a", NOON, [self.describe(face=self.anna, width=18, length=9)])
        self.assertEqual(len(looks.faces), 1)
        self.assertAlmostEqual(float(looks.quality[0]), 0.25, places=5)

    def test_nobody_was_there(self) -> None:
        looks = combine("a", NOON, [Description(None, None)])
        self.assertEqual((len(looks.faces), looks.clothes), (0, None))
        looks = combine("a", NOON, [])
        self.assertEqual((len(looks.faces), looks.clothes), (0, None))

    def test_adds_what_was_known_before(self) -> None:
        former = self.see(self.anna, self.red, ruled_out=frozenset({BEN}))._replace(
            quality=np.array([0.5], np.float32)
        )
        looks = combine(
            "a",
            NOON,
            [
                self.describe(face=self.ben, length=11),
                self.describe(face=self.ben, length=9),
            ],
        )
        both = matching.add(looks, former)
        self.assertEqual(len(both.faces), 3)
        self.assertEqual(list(both.quality), sorted(both.quality, reverse=True))
        self.assertAlmostEqual(float(both.faces[1] @ self.anna), 1, places=5)
        self.assertIs(both.clothes, former.clothes)
        self.assertEqual(both.ruled_out, {BEN})


class TestGroups(PeopleTest):
    def test_finds_those_who_are_the_same(self) -> None:
        people = [
            self.see(id="a1", face=self.make.like(self.anna, 0.85)),
            self.see(id="b1", clothes=self.make.like(self.blue, 0.9)),
            self.see(id="a2", face=self.make.like(self.anna, 0.85), time=NOON + DAY),
            self.see(id="x", face=self.make.new(FACE_LENGTH)),
            self.see(id="a3", face=self.make.like(self.anna, 0.85)),
            self.see(id="b2", clothes=self.make.like(self.blue, 0.9)),
            # on another day, that can be somebody else
            self.see(id="c", clothes=self.blue, time=NOON + DAY),
            self.see(id="nothing"),
        ]
        groups = [sorted(ids) for ids in group(people)]
        self.assertEqual(groups, [["a1", "a2", "a3"], ["b1", "b2"]])

    def test_does_not_go_from_one_to_the_next(self) -> None:
        """Everybody is similar to the next one, but the first and last ones aren't."""
        steps = [self.red]

        for _ in range(8):
            steps.append(self.make.like(steps[-1], 0.75))

        people = [self.see(id=str(i), clothes=step) for i, step in enumerate(steps)]

        for ids in group(people):
            self.assertLessEqual(max(map(int, ids)) - min(map(int, ids)), 2)

    def test_same_clothes_but_another_face(self) -> None:
        people = [self.see(self.anna, self.red), self.see(self.ben, self.red)]
        self.assertEqual(group(people), [])
        self.assertEqual(len(group([*people, self.see(self.anna, self.red)])), 1)

    def test_nobody(self) -> None:
        self.assertEqual(group([]), [])
        self.assertEqual(group([self.see(self.anna, self.red)]), [])


if __name__ == "__main__":
    unittest.main()
