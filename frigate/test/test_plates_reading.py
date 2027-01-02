"""Tests for finding out what a license plate says from several pictures."""

import unittest

from frigate.plates.reading import (
    MAX_VOTES,
    Reading,
    find_known,
    normalize,
    pool,
    read,
)
from frigate.test.plates import look


class TestReading(unittest.TestCase):
    def read(self, *looks, former: Reading | None = None) -> Reading:
        found = read(looks, former)
        assert found is not None
        return found

    def test_one_clear_picture(self) -> None:
        found = self.read(look("ABC1234"))
        self.assertEqual(found.text, "ABC1234")
        self.assertTrue(found.is_sure)

    def test_small_ones_are_never_certain(self) -> None:
        found = self.read(look("ABC1234", width=49))
        self.assertEqual(found.text, "ABC1234")
        self.assertGreater(found.certainty, 0.9)
        self.assertFalse(found.is_sure)

    def test_nothing_to_read(self) -> None:
        self.assertIsNone(read([]))
        self.assertIsNone(read([look("")]))

    def test_pictures_vote(self) -> None:
        wrong = look("ABC1284", sure=0.8)
        right = look("ABC1234", sure=0.8)
        self.assertEqual(self.read(wrong, right, right).text, "ABC1234")
        self.assertGreater(
            self.read(right, right, right).certainty, self.read(right).certainty
        )

    def test_wider_ones_count_more(self) -> None:
        small = look("ABC1284", width=30, sure=0.9)
        found = self.read(small, small, small, look("ABC1234", width=90, sure=0.9))
        self.assertEqual((found.text, found.width), ("ABC1234", 90))

    def test_one_that_lost_a_character(self) -> None:
        """Place by place, it would be a mixture of both, which nobody has read."""
        found = self.read(look("AB1234", sure=0.7), look("ABC1234"), look("ABC1234"))
        self.assertEqual(found.text, "ABC1234")

    def test_characters_that_look_alike_dont_make_it_uncertain(self) -> None:
        found = self.read(look("ABC1230", p6=("O", 0.45)))
        self.assertTrue(found.is_sure)
        self.assertFalse(self.read(look("ABC1234", p6=("9", 0.45))).is_sure)

    def test_more_pictures_later(self) -> None:
        looks = [look("ABC1234", width, 0.8) for width in (50, 70, 60)]
        together = self.read(*looks)
        bit_by_bit = self.read(looks[2], former=self.read(*looks[:2]))
        self.assertEqual(bit_by_bit.text, together.text)
        self.assertAlmostEqual(bit_by_bit.certainty, together.certainty, 4)
        self.assertAlmostEqual(bit_by_bit.votes, together.votes, 4)
        self.assertIs(read([], together), together)

    def test_parked_car_doesnt_get_ever_more_certain(self) -> None:
        unclear = look("ABC1234", p6=("9", 0.45))
        found = None

        for _ in range(50):
            found = read([unclear], found)

        assert found is not None
        self.assertEqual(found.votes, MAX_VOTES)
        self.assertFalse(found.is_sure)


class TestKnownPlates(unittest.TestCase):
    def find(self, *looks, known=("ABC1234", "XYZ777")) -> str | None:
        found = read(looks)
        assert found is not None
        return find_known(found, {text: text for text in known})

    def test_the_same(self) -> None:
        self.assertEqual(self.find(look("ABC1234")), "ABC1234")
        self.assertIsNone(self.find(look("ABC1235")))
        self.assertIsNone(self.find(look("ABC1234"), known=()))

    def test_nearly_certain(self) -> None:
        """Only one of both is known, so it's that one."""
        unclear = look("ABC1284", p5=("3", 0.4))
        self.assertEqual(self.find(unclear), "ABC1234")
        self.assertIsNone(self.find(look("ABC1284", p5=("3", 0.4), width=49)))

    def test_two_that_may_be_it(self) -> None:
        unclear = look("ABC1284", p5=("3", 0.4))
        # that's what it seems to say
        self.assertEqual(self.find(unclear, known=("ABC1234", "ABC1284")), "ABC1284")
        unclear = look("ABC1284", p5=("3", 0.3), p6=("9", 0.3))
        self.assertIsNone(self.find(unclear, known=("ABC1234", "ABC1289")))

    def test_cant_be_told_apart(self) -> None:
        self.assertEqual(self.find(look("A0I8"), known=("AOIB",)), "AOIB")


class TestTexts(unittest.TestCase):
    def test_normalize(self) -> None:
        self.assertEqual(normalize(" b-md 12.3é "), "BMD123")

    def test_pool(self) -> None:
        self.assertEqual(pool("OQDIB0189Z"), "0001801" + "89Z")


if __name__ == "__main__":
    unittest.main()
