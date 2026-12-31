"""Tests for finding out who somebody is by their face and clothes."""

import unittest

import numpy as np

from frigate.people import matching
from frigate.people.matching import (
    Acquaintances,
    By,
    Description,
    Face,
    Faces,
    combine,
    group,
)
from frigate.people.store import CLOTHES_LENGTH, FACE_LENGTH, NO_FACES, Looks

NOON = 1_700_000_000.0
HOUR = 3600.0
DAY = 24 * HOUR

ANNA, BEN = 1, 2

# how much can be seen of a face
CLEAR = 0.3
BLURRED = 0.05

# where a face and whoever has it are, which doesn't matter for most tests
SOMEWHERE = (0.4, 0.1, 0.45, 0.2, 0.35, 0.5)


def compare(face: np.ndarray, other: np.ndarray) -> float:
    """Tell how similar two faces are that can be seen well."""
    faces = [Faces.with_numbers(f[None], np.zeros(1)) for f in (face, other)]
    return float(faces[0].compare(faces[1])[0, 0])


class Maker:
    """Makes numbers that are as similar to others as they should be."""

    def __init__(self) -> None:
        self.random = np.random.default_rng(7)

    def new(self, length: int) -> np.ndarray:
        """Make some that have nothing in common with any others."""
        numbers = self.random.normal(size=length)
        return (numbers / np.linalg.norm(numbers)).astype(np.float32)

    def like(self, numbers: np.ndarray, likeness: float) -> np.ndarray:
        """Make some that are that similar when they are compared."""
        other = self.new(len(numbers))

        if len(numbers) != FACE_LENGTH:
            return self.mix(numbers, other, likeness)

        # for faces, it also counts how similar they are to usual ones
        low, high = -1.0, 1.0

        for _ in range(20):
            middle = (low + high) / 2
            is_less = compare(numbers, self.mix(numbers, other, middle)) < likeness
            low, high = (middle, high) if is_less else (low, middle)

        return self.mix(numbers, other, low)

    @staticmethod
    def mix(numbers: np.ndarray, other: np.ndarray, share: float) -> np.ndarray:
        """Turn other numbers towards some, until the cosine between them is this."""
        aside = other - (other @ numbers) * numbers
        aside /= np.linalg.norm(aside)
        return (share * numbers + (1 - share**2) ** 0.5 * aside).astype(np.float32)


class PeopleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.make = Maker()
        self.anna, self.ben = (self.make.new(FACE_LENGTH) for _ in range(2))
        self.red, self.blue = (self.make.new(CLOTHES_LENGTH) for _ in range(2))
        self.count = 0

    def see(
        self,
        face=None,
        clothes=None,
        time=NOON,
        detail=CLEAR,
        place=SOMEWHERE,
        **fields,
    ) -> Looks:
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
            np.full(len(faces), detail, np.float32),
            np.tile(np.array(place, np.float32), (len(faces), 1)),
            clothes,
            **fields,
        )

    def know(self, person: int, face=None, clothes=None, **fields) -> Looks:
        return self.see(face, clothes, person=person, **{"is_certain": True, **fields})

    def describe(
        self,
        clothes=None,
        face=None,
        width=60.0,
        length=11.0,
        detail=CLEAR,
        place=SOMEWHERE,
    ):
        return Description(
            clothes,
            None if face is None else Face(face * length, width, detail, place),
        )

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
        self.assertAlmostEqual(float(np.linalg.norm(usual)), 1, places=5)
        child, stranger = (
            self.make.mix(usual, self.make.new(FACE_LENGTH), 0.78) for _ in range(2)
        )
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

    def test_blurred_faces_have_to_be_more_similar(self) -> None:
        """The less can be seen of two strangers, the more they look alike."""
        stranger, same = (self.make.like(self.anna, value) for value in (0.56, 0.7))

        for known, seen, is_sure in (
            (CLEAR, CLEAR, True),
            (CLEAR, BLURRED, True),
            (BLURRED, CLEAR, True),
            (BLURRED, BLURRED, False),
        ):
            with self.subTest(known=known, seen=seen):
                people = [self.know(ANNA, self.anna, detail=known)]
                guess = self.recognize(self.see(stranger, detail=seen), people)
                self.assertEqual((guess.person, guess.is_sure), (ANNA, is_sure))
                guess = self.recognize(self.see(same, detail=seen), people)
                self.assertEqual((guess.person, guess.is_sure), (ANNA, True))

    def test_nobody_learns_from_names_that_were_given_by_a_face(self) -> None:
        wrong = self.make.like(self.anna, 0.5)
        known = [self.know(ANNA, self.anna), self.know(ANNA, wrong, is_certain=False)]
        others = self.see(self.make.like(wrong, 0.7))
        guess = self.recognize(others, known)
        self.assertTrue(guess is None or not guess.is_sure)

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
        stranger = self.make.like(self.anna, 0.1)
        self.assertIsNone(self.recognize(self.see(stranger, self.red), self.known))

    def test_a_blurred_face_is_not_another_one(self) -> None:
        """If nobody can tell, the clothes are still a hint."""
        known = [self.know(ANNA, self.anna, self.red, detail=BLURRED)]

        for likeness, by in ((0.3, By.CLOTHES), (0.1, None)):
            face = self.make.like(self.anna, likeness)
            guess = self.recognize(self.see(face, self.red, detail=BLURRED), known)
            self.assertEqual(guess and guess.by, by)

    def test_together_with_a_similar_face_they_are_enough(self) -> None:
        face = self.make.like(self.anna, 0.42)
        same = self.see(face, self.make.like(self.red, 0.8))
        self.assertTrue(self.recognize(same, self.known).is_sure)

        for clothes, time in ((self.blue, NOON), (self.red, NOON + DAY), (None, NOON)):
            guess = self.recognize(self.see(face, clothes, time=time), self.known)
            self.assertEqual((guess.person, guess.is_sure), (ANNA, False))

    def test_other_clothes_speak_against_a_similar_face(self) -> None:
        """Those who are there at the same time are often mistaken for each other."""
        similar, clear = (self.make.like(self.anna, v) for v in (0.56, 0.64))
        other = self.make.like(self.red, 0.1)
        no = self.see(clothes=self.blue, ruled_out=frozenset({ANNA}))

        for face, clothes, time, is_sure in (
            (similar, other, NOON, False),
            (clear, other, NOON, True),
            # what she wears may be hard to see
            (similar, self.make.like(self.red, 0.35), NOON, True),
            (similar, None, NOON, True),
            # she wears something else the next day
            (similar, other, NOON + DAY, True),
        ):
            looks = self.see(face, clothes, time=time)
            guess = self.recognize(looks, [self.known[0]], [no])
            self.assertEqual((guess.person, guess.is_sure), (ANNA, is_sure))

        # nobody has seen her yet that day, but somebody who isn't her
        before = self.know(ANNA, self.anna, self.red, time=NOON - DAY)

        for clothes, is_sure in ((self.blue, False), (other, True)):
            guess = self.recognize(self.see(similar, clothes), [before], [no])
            self.assertEqual((guess.person, guess.is_sure), (ANNA, is_sure))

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
                detail=0.04 * (i % 8),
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
    def test_leaves_out_somebody_else_who_was_close_by(self) -> None:
        worse = self.make.like(self.anna, 0.7)
        looks = combine(
            "a",
            NOON,
            [
                self.describe(self.make.like(self.red, 0.8), self.anna),
                self.describe(self.blue, self.ben),
                self.describe(self.make.like(self.red, 0.8)),
                self.describe(self.make.like(self.red, 0.8)),
                self.describe(face=worse, length=9, detail=BLURRED),
            ],
        )
        self.assertGreater(float(looks.clothes @ self.red), 0.9)
        self.assertAlmostEqual(float(np.linalg.norm(looks.clothes)), 1, places=5)
        self.assertEqual(looks.faces.shape, (2, FACE_LENGTH))
        # the best one is first
        np.testing.assert_allclose(looks.faces, [self.anna, worse], atol=1e-5)
        np.testing.assert_allclose(looks.detail, [CLEAR, BLURRED])

    def test_leaves_out_faces_that_nobody_can_tell_apart(self) -> None:
        for bad in ({"width": 15}, {"length": 7.9}):
            looks = combine("a", NOON, [self.describe(face=self.anna, **bad)])
            self.assertEqual(len(looks.faces), 0, bad)

        looks = combine("a", NOON, [self.describe(face=self.anna, width=18, length=9)])
        self.assertEqual(len(looks.faces), 1)
        self.assertAlmostEqual(float(looks.quality[0]), 0.25, places=5)

    def test_the_saved_picture_decides_who_it_is(self) -> None:
        saved = self.make.like(self.blue, 0.5)
        descriptions = [
            self.describe(self.red, self.anna),
            self.describe(self.make.like(self.red, 0.9), self.anna),
            self.describe(self.blue, self.ben),
            # nobody knows whose that is
            self.describe(face=self.make.new(FACE_LENGTH)),
        ]
        looks = combine("a", NOON, descriptions)
        self.assertGreater(float(looks.clothes @ self.red), 0.9)

        looks = combine("a", NOON, descriptions, saved)
        np.testing.assert_allclose(looks.clothes, self.blue, atol=1e-5)
        np.testing.assert_allclose(looks.faces, [self.ben], atol=1e-5)

        # they are in none of the others
        for others in (descriptions[:2] + descriptions[3:], []):
            looks = combine("a", NOON, others, saved)
            np.testing.assert_allclose(looks.clothes, saved, atol=1e-5)
            self.assertEqual(len(looks.faces), 0)

    def test_finds_who_wears_the_same(self) -> None:
        looks = self.see(clothes=self.red)
        others = [
            self.see(self.anna),
            self.see(clothes=self.blue),
            self.see(clothes=self.make.like(self.red, 0.5)),
            self.see(clothes=self.make.like(self.red, 0.6)),
        ]
        self.assertIs(matching.find_alike(looks, others, 0.4), others[3])
        self.assertIsNone(matching.find_alike(looks, others, 0.7))
        self.assertIsNone(matching.find_alike(self.see(self.anna), others, 0.1))

    def test_nobody_was_there(self) -> None:
        looks = combine("a", NOON, [Description(None, None)])
        self.assertEqual((len(looks.faces), looks.clothes), (0, None))
        looks = combine("a", NOON, [])
        self.assertEqual((len(looks.faces), looks.clothes), (0, None))

    def test_adds_what_was_known_before(self) -> None:
        former = self.see(
            self.anna, self.red, detail=BLURRED, ruled_out=frozenset({BEN})
        )._replace(quality=np.array([0.5], np.float32))
        looks = combine(
            "a",
            NOON,
            [
                self.describe(face=self.ben, length=11),
                self.describe(face=self.make.like(self.ben, 0.9), length=9),
            ],
        )
        both = matching.add(looks, former)
        self.assertEqual(len(both.faces), 3)
        self.assertEqual(list(both.quality), sorted(both.quality, reverse=True))
        np.testing.assert_array_equal(both.faces[1], former.faces[0])
        np.testing.assert_allclose(both.detail, [CLEAR, BLURRED, CLEAR])
        self.assertEqual(both.places.shape, (3, len(SOMEWHERE)))
        self.assertIs(both.clothes, former.clothes)
        self.assertEqual(both.ruled_out, {BEN})

    def test_the_same_picture_only_counts_once(self) -> None:
        """Otherwise, two that are similar by chance would be as good as proof."""
        # that's how they are stored
        former = self.see(self.anna.astype(np.float16).astype(np.float32))
        near = self.make.mix(self.anna, self.make.new(FACE_LENGTH), 0.99)
        both = matching.add(self.see([self.anna, near]), former)
        np.testing.assert_array_equal(both.faces, [self.anna, near])
        self.assertEqual(len(matching.add(self.see(near), former).faces), 2)

        for looks, other in ((self.see(), former), (former, self.see())):
            self.assertEqual(len(matching.add(looks, other).faces), 1)


class TestPosters(PeopleTest):
    """A face that stays where it is while people walk past it isn't theirs."""

    def setUp(self) -> None:
        super().setUp()
        self.poster = self.make.new(FACE_LENGTH)

    def at(self, left: float, right: float) -> tuple[float, ...]:
        """Somebody who's in front of the poster, with their left and right end."""
        return (0.4, 0.1, 0.45, 0.2, left, right)

    def test_somebody_walks_past_one(self) -> None:
        # it's never found at quite the same place
        places = [self.at(0.3 + 0.03 * i, 0.44 + 0.03 * i) for i in range(4)]
        places[1] = (0.402, 0.103, 0.453, 0.206, *places[1][4:])
        passing = [self.describe(face=self.poster, place=place) for place in places]
        own = self.describe(face=self.anna, place=(0.7, 0.1, 0.75, 0.2, 0.65, 0.8))
        looks = combine("a", NOON, [*passing, own])
        np.testing.assert_allclose(looks.faces, [self.anna], atol=1e-5)
        np.testing.assert_allclose(looks.places, [own.face.place], atol=1e-5)

        # it's the same if a device tells one after the other, while it sees them
        looks = combine("a", NOON, [passing[0], own])
        self.assertEqual(len(looks.faces), 2)
        looks = matching.add(combine("a", NOON, passing[2:3]), looks)
        np.testing.assert_allclose(looks.faces, [self.anna], atol=1e-5)

    def test_somebody_stands_still(self) -> None:
        for why, left, right in (
            ("they move a bit", 0.31, 0.46),
            ("they raise an arm", 0.25, 0.44),
            ("they raise both", 0.25, 0.5),
        ):
            with self.subTest(why):
                looks = combine(
                    "a",
                    NOON,
                    [
                        self.describe(face=self.anna, place=self.at(*sides))
                        for sides in ((0.3, 0.44), (left, right))
                    ],
                )
                self.assertEqual(len(looks.faces), 2)

    def test_nobody_gets_the_name_of_who_passed_it_before(self) -> None:
        def pass_by(left: float) -> dict:
            face = self.make.like(self.poster, 0.95)
            return {"face": face, "place": self.at(left, left + 0.14)}

        known = [self.know(ANNA, **pass_by(0.3))]
        # nobody can tell from a single picture
        self.assertTrue(self.recognize(self.see(**pass_by(0.31)), known).is_sure)
        self.assertIsNone(self.recognize(self.see(**pass_by(0.36)), known))

        # by now, her own face is known as well
        known.append(self.know(ANNA, self.anna))
        self.assertIsNone(self.recognize(self.see(**pass_by(0.36)), known))
        anna = self.see(self.make.like(self.anna, 0.9))
        self.assertTrue(self.recognize(anna, known).is_sure)

    def test_those_who_passed_it_are_not_the_same(self) -> None:
        people = [
            self.see(
                [self.make.like(self.poster, 0.95)],
                self.make.new(CLOTHES_LENGTH),
                place=self.at(left, left + 0.14),
            )
            for left in (0.28, 0.32, 0.36, 0.4)
        ]
        self.assertEqual(group(people), [])
        # unless their clothes say so
        people[3] = people[3]._replace(clothes=people[0].clothes)
        self.assertEqual(group(people), [[people[0].id, people[3].id]])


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

    def test_blurred_faces(self) -> None:
        """They have to be more similar, but don't make anybody somebody else."""
        for likeness, clothes, detail, are_same in (
            (0.56, None, CLEAR, True),
            (0.56, None, BLURRED, False),
            (0.7, None, BLURRED, True),
            (0.3, self.red, BLURRED, True),
            (0.1, self.red, BLURRED, False),
        ):
            with self.subTest(likeness=likeness, clothes=clothes, detail=detail):
                faces = self.anna, self.make.like(self.anna, likeness)
                people = [self.see(face, clothes, detail=detail) for face in faces]
                self.assertEqual(len(group(people)), int(are_same))

    def test_nobody(self) -> None:
        self.assertEqual(group([]), [])
        self.assertEqual(group([self.see(self.anna, self.red)]), [])


if __name__ == "__main__":
    unittest.main()
