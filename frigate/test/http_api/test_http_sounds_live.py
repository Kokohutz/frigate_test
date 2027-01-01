"""Tests for taking in what devices hear live."""

import time

from frigate.sounds.keeper import HeardSound
from frigate.sounds.kinds import KINDS, SoundEnum, get_limit, get_live_limit
from frigate.sounds.report import NamedSound
from frigate.test.http_api.base_sounds_test import MODEL, SoundsTestCase

URL = "/sounds/live/front_door"
CLEAR = 48000
DULL = 8000


class TestLiveSounds(SoundsTestCase):
    def tell(self, **body: object) -> dict[str, object]:
        """Make what a device says."""
        return {"model": MODEL["id"], "rate": CLEAR, "loudness": -20, **body}

    def test_tells_what_to_listen_for(self) -> None:
        with self.open_app(listen=["bark", "co_alarm", "shatter"]) as client:
            for rate in (CLEAR, DULL):
                with self.subTest(rate=rate):
                    response = client.get(URL, params={"rate": rate})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(
                        response.json(),
                        {
                            # the other alarm is known by its rhythm
                            "classes": {"bark": [75, 76, 77, 78], "shatter": [443]},
                            "limits": {
                                label: get_live_limit(SoundEnum(label), rate)
                                for label in ("bark", "shatter")
                            },
                            "sure": {
                                label: get_live_limit(SoundEnum(label), rate)
                                for label in ("bark", "shatter")
                            },
                            "alike": {},
                        },
                    )

            self.assertEqual(client.get(URL).status_code, 422)

    def test_tells_what_could_be_something_else(self) -> None:
        siren, car_alarm = SoundEnum.siren, SoundEnum.car_alarm
        classes = {label: list(KINDS[label].classes) for label in (siren, car_alarm)}
        # these are enough for the one to be in doubt
        limits = {label: get_limit(label, CLEAR) for label in (siren, car_alarm)}

        for listen, alike in (
            ([siren, car_alarm], {siren: car_alarm, car_alarm: siren}),
            # nobody wants to know about the other one
            ([siren], {siren: car_alarm}),
            ([car_alarm], {car_alarm: siren}),
        ):
            with self.subTest(listen), self.open_app(listen=listen) as client:
                wanted = client.get(URL, params={"rate": CLEAR}).json()
                self.assertEqual(
                    wanted,
                    {
                        "classes": classes,
                        "limits": limits,
                        "sure": {
                            label: get_live_limit(label, CLEAR) for label in listen
                        },
                        "alike": alike,
                    },
                )

                # the device has made sure that it's not the other one
                self.kept.clear()
                sounds = {siren: [0.9, 2, 0], car_alarm: [0.9, 2, 0]}
                client.post(URL, json=self.tell(sounds=sounds))
                [found] = self.kept
                self.assertEqual({heard.sound.label for heard in found}, set(listen))

    def test_nobody_has_to_listen(self) -> None:
        sounds = {"bark": [0.9, 2, 0]}

        for why, settings, url, model in (
            ("it's turned off", {"enabled": False}, URL, MODEL),
            ("everything is known without", {"listen": ["co_alarm"]}, URL, MODEL),
            ("there's no such camera", {}, "/sounds/live/attic", MODEL),
            ("there's no model", {}, URL, None),
        ):
            self.model.return_value = model

            with self.subTest(why), self.open_app(**settings) as client:
                response = client.get(url, params={"rate": CLEAR})
                self.assertEqual(response.status_code, 404)
                response = client.post(url, json=self.tell(sounds=sounds))
                self.assertEqual(response.status_code, 404)
                self.assertEqual(self.kept, [])

    def test_keeps_what_is_sure_enough(self) -> None:
        body = self.tell(
            sounds={
                "bark": [0.9, 2.5, 0.2],
                # it would be enough in a recording
                "crying": [KINDS[SoundEnum.crying].limit + 0.05, 2, 0],
                "speech": [1, 2, 0],
            }
        )

        with self.open_app(listen=["bark", "crying"]) as client:
            before = time.time()
            response = client.post(URL, json=body)
            after = time.time()
            self.assertEqual(response.status_code, 200)

        [[heard]] = self.kept
        self.assertEqual(
            heard._replace(sound=None), HeardSound("front_door", None, -20)
        )
        self.assertIsInstance(heard.sound, NamedSound)
        self.assertEqual(heard.sound.label, SoundEnum.bark)
        self.assertGreater(heard.sound.score, 0.95)
        self.assertTrue(before <= heard.sound.start + 2.5 <= after)
        self.assertAlmostEqual(heard.sound.end - heard.sound.start, 2.3)

    def test_dull_microphones_have_other_limits(self) -> None:
        likelihood = (
            get_live_limit(SoundEnum.shatter, DULL)
            + get_live_limit(SoundEnum.shatter, CLEAR)
        ) / 2
        sounds = {"shatter": [likelihood, 1, 0]}

        with self.open_app() as client:
            for rate, count in ((CLEAR, 0), (DULL, 1)):
                with self.subTest(rate=rate):
                    self.kept.clear()
                    client.post(URL, json=self.tell(rate=rate, sounds=sounds))
                    self.assertEqual(sum(len(found) for found in self.kept), count)

    def test_another_model_has_other_limits(self) -> None:
        body = self.tell(model="former", sounds={"bark": [0.9, 2, 0]})

        with self.open_app() as client:
            self.assertEqual(client.post(URL, json=body).status_code, 404)
            self.assertEqual(self.kept, [])

    def test_refuses_nonsense(self) -> None:
        with self.open_app() as client:
            for sounds in (
                {"bark": [0.9, 1, 2]},
                {"bark": [1.1, 2, 1]},
                {"bark": [0.9, -1, -2]},
                {"bark": [0.9, 2]},
                {"thunder": [0.9, 2, 1]},
            ):
                with self.subTest(sounds):
                    response = client.post(URL, json=self.tell(sounds=sounds))
                    self.assertEqual(response.status_code, 422)

            self.assertEqual(self.kept, [])

    def test_viewers_may_not_add_events(self) -> None:
        headers = {"remote-user": "guest", "remote-role": "viewer"}

        with self.open_app() as client:
            response = client.get(URL, params={"rate": CLEAR}, headers=headers)
            self.assertEqual(response.status_code, 403)
            response = client.post(
                URL, json=self.tell(sounds={"bark": [0.9, 2, 0]}), headers=headers
            )
            self.assertEqual(response.status_code, 403)
            self.assertEqual(self.kept, [])
