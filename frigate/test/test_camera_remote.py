"""Finding out whether a camera moves and talks, and what that needs in the settings."""

import json
import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np

from frigate.camera_remote import (
    Address,
    Found,
    Login,
    State,
    TalkTrouble,
    TalkWay,
    add_talk,
    can_talk,
    find,
    get_address,
    get_sources,
)
from frigate.camera_remote.app_talk import _scramble_vigi
from frigate.camera_remote.one_connection import share
from frigate.camera_remote.sound import SILENCE, level_of, measure
from frigate.test.fake_remote_camera import RemoteCamera

HOST = "127.0.0.2"
LOGIN = Login("admin", "pass word")
RTSP_FOUND = Found(State.FOUND, talk=TalkWay.RTSP)


class TestFind(unittest.IsolatedAsyncioTestCase):
    async def _find(
        self, camera: RemoteCamera, login: Login = LOGIN, *others: str
    ) -> Found:
        self.addCleanup(camera.stop)
        source = f"rtsp://admin:pass%20word@{HOST}:{camera.rtsp_port}/live#video=h264"
        # nobody is on the first one
        app_port = camera.app_port or 1

        with (
            patch("frigate.camera_remote.ONVIF_PORTS", (camera.onvif_port,)),
            patch("frigate.camera_remote.TAPO_PORT", app_port),
            patch("frigate.camera_remote.app_talk.TAPO_PORT", app_port),
        ):
            return await find(Address(HOST, login), [source, *others])

    async def test_finds_what_it_can_do(self) -> None:
        camera = RemoteCamera(HOST)
        found = await self._find(camera)
        self.assertEqual(found.state, State.FOUND)
        self.assertEqual(found.port, camera.onvif_port)
        self.assertEqual(found.talk, TalkWay.RTSP)
        self.assertEqual(found.make, "tplink")
        assert found.abilities is not None
        self.assertTrue(found.abilities.turns)
        self.assertTrue(found.abilities.zooms)
        self.assertFalse(found.abilities.focuses)
        self.assertEqual(found.abilities.presets, 2)
        self.assertTrue(found.abilities.speaker)
        self.assertFalse(found.abilities.plain_password)
        self.assertFalse(found.abilities.wrong_time)

    async def test_finds_nothing_that_is_not_there(self) -> None:
        found = await self._find(
            RemoteCamera(HOST, turns=False, zooms=False, speaker=False)
        )
        assert found.abilities is not None
        self.assertFalse(found.abilities.is_movable)
        self.assertFalse(found.abilities.speaker)
        self.assertIsNone(found.talk)

    async def test_says_why_nobody_can_talk(self) -> None:
        # its app can, but nobody else as long as that's off there
        found = await self._find(RemoteCamera(HOST, speaker=False))
        self.assertIsNone(found.talk)
        self.assertEqual(found.talk_trouble, TalkTrouble.CLOSED)

    async def test_talks_like_the_app(self) -> None:
        camera = RemoteCamera(HOST, app_password="my app")
        found = await self._find(camera)
        self.assertEqual((found.talk, found.talk_trouble), (TalkWay.TAPO, None))
        self.assertEqual(camera.app_refused, 0)

        found = await self._find(camera, LOGIN, f"tapo://my%20app@{HOST}")
        self.assertEqual((found.talk, found.talk_trouble), (TalkWay.TAPO, None))
        self.assertEqual(camera.app_refused, 0)

    async def test_tells_that_the_saved_password_is_wrong(self) -> None:
        camera = RemoteCamera(HOST, app_password="my app")
        found = await self._find(camera, LOGIN, f"tapo://other@{HOST}")
        self.assertEqual(found.talk, TalkWay.TAPO)
        self.assertEqual(found.talk_trouble, TalkTrouble.REFUSED)
        self.assertEqual(camera.app_refused, 1)

    async def test_knows_how_to_log_in(self) -> None:
        found = await self._find(RemoteCamera(HOST, wants_plain_password=True))
        assert found.abilities is not None
        self.assertTrue(found.abilities.plain_password)

    async def test_copes_with_a_wrong_clock(self) -> None:
        found = await self._find(RemoteCamera(HOST, clock_error=-7200))
        assert found.abilities is not None
        self.assertTrue(found.abilities.wrong_time)

    async def test_hardly_tries_a_wrong_password(self) -> None:
        camera = RemoteCamera(HOST)
        found = await self._find(camera, Login("admin", "wrong"))
        self.assertEqual(found.state, State.LOGIN)
        self.assertIsNone(found.abilities)
        # many cameras lock everybody out after five
        self.assertLessEqual(camera.refused, 3)

    async def test_nobody_there(self) -> None:
        camera = RemoteCamera(HOST)
        camera.stop()

        with (
            patch("frigate.camera_remote.ONVIF_PORTS", (camera.onvif_port,)),
            patch("frigate.camera_remote.TAPO_PORT", 1),
        ):
            found = await find(Address(HOST, LOGIN), [])

        self.assertEqual(found, Found(State.SILENT))


def _settings(sources: list[str], path: str = "rtsp://127.0.0.1:8554/yard") -> dict:
    return {
        "go2rtc": {"streams": {"yard": sources}},
        "cameras": {"yard": {"ffmpeg": {"inputs": [{"path": path}]}}},
    }


class TestSettings(unittest.TestCase):
    def test_video_alone_does_not_let_anybody_talk(self) -> None:
        # this said that everything is turned on, though there was no microphone
        saved = _settings(["rtsp://u:p@10.0.0.5/stream1"])

        for found in (
            Found(State.FOUND, talk=TalkWay.TAPO),
            Found(State.FOUND, talk_trouble=TalkTrouble.CLOSED),
            Found(State.FOUND),
        ):
            with self.subTest(found):
                self.assertFalse(can_talk(saved, "yard", found))

    def test_follows_a_restream_to_the_camera(self) -> None:
        saved = _settings(["rtsp://me:a%40b@10.0.0.5:554/s1", "ffmpeg:yard#audio=opus"])
        self.assertEqual(get_sources(saved, "yard"), saved["go2rtc"]["streams"]["yard"])
        self.assertEqual(
            get_address(saved, "yard"), Address("10.0.0.5", Login("me", "a@b"))
        )

    def test_leaves_variables_as_they_are(self) -> None:
        saved = _settings(["rtsp://{FRIGATE_USER}:{FRIGATE_PW}@{FRIGATE_CAM}/s1"])
        self.assertEqual(
            get_address(saved, "yard"),
            Address("{FRIGATE_CAM}", Login("{FRIGATE_USER}", "{FRIGATE_PW}")),
        )

    def test_uses_what_is_set_already(self) -> None:
        saved = _settings(["rtsp://me:pw@10.0.0.5/s1"])
        saved["cameras"]["yard"]["onvif"] = {"host": "10.0.0.6", "port": 80}
        self.assertEqual(get_address(saved, "yard"), Address("10.0.0.6", None, 80))

    def test_no_address(self) -> None:
        self.assertIsNone(get_address(_settings(["exec:something"]), "yard"))
        self.assertIsNone(get_address({}, "yard"))

    def test_knows_whether_talking_is_on(self) -> None:
        for source, is_on in {
            "rtsp://10.0.0.5/s1": True,
            "rtsp://10.0.0.5/s1#backchannel=1": True,
            "rtsp://10.0.0.5/s1#backchannel=0": False,
            # go2rtc takes any option as a no
            "rtsp://10.0.0.5/s1#video=h264": False,
            "ffmpeg:rtsp://10.0.0.5/s1": False,
            "tapo://password@10.0.0.5": True,
        }.items():
            with self.subTest(source):
                self.assertEqual(
                    can_talk(_settings([source]), "yard", RTSP_FOUND), is_on
                )

    def test_adds_a_way_to_talk(self) -> None:
        source = "rtsp://me:pw@10.0.0.5/s1"
        saved = _settings([f"{source}#backchannel=0"])
        streams = add_talk(saved, "yard", Found(State.FOUND, talk=TalkWay.RTSP), None)
        self.assertEqual(streams, {"yard": [f"{source}#backchannel=0", source]})
        assert streams is not None
        saved["go2rtc"]["streams"] = streams
        self.assertTrue(can_talk(saved, "yard", RTSP_FOUND))

    def test_makes_a_stream_if_there_is_none(self) -> None:
        source = "rtsp://me:pw@10.0.0.5/s1"
        saved = _settings([], source)
        del saved["go2rtc"]
        self.assertEqual(
            add_talk(saved, "yard", Found(State.FOUND, talk=TalkWay.RTSP), None),
            {"yard": [f"{source}#backchannel=0", source]},
        )

    def test_talks_to_the_camera_and_not_to_what_is_in_between(self) -> None:
        source = "rtsp://me:pw@10.0.0.5/s1#backchannel=0"
        saved = _settings(["rtsp://10.0.0.9/copy#backchannel=0", source])
        streams = add_talk(saved, "yard", Found(State.FOUND, talk=TalkWay.RTSP), None)
        assert streams is not None
        self.assertEqual(streams["yard"][-1], "rtsp://me:pw@10.0.0.5/s1")

    def test_uses_the_password_of_the_app(self) -> None:
        source = "rtsp://me:pw@10.0.0.5/stream1"
        saved = _settings([source, "tapo://old@10.0.0.5"])
        self.assertEqual(
            add_talk(saved, "yard", Found(State.FOUND, talk=TalkWay.TAPO), "a/b#c"),
            {"yard": [source, "tapo://a%2Fb%23c@10.0.0.5"]},
        )
        self.assertIsNone(
            add_talk(saved, "yard", Found(State.FOUND, talk=TalkWay.TAPO), None)
        )

    def test_asks_dahua_for_its_speaker(self) -> None:
        source = "rtsp://u:p@10.0.0.5/cam/realmonitor?channel=1&subtype=0"
        found = Found(State.FOUND, talk=TalkWay.RTSP, talk_ending="&proto=Onvif")
        streams = add_talk(_settings([f"{source}#backchannel=0"]), "yard", found, None)
        self.assertEqual(
            streams,
            {"yard": [f"{source}#backchannel=0", f"{source}&proto=Onvif"]},
        )

    def test_uses_the_login_of_the_camera(self) -> None:
        source = "rtsp://admin:{FRIGATE_PASSWORD}@10.0.0.5/live"
        for way, speaker in {
            TalkWay.HIKVISION: "isapi://admin:{FRIGATE_PASSWORD}@10.0.0.5:80/",
            TalkWay.VIGI: "vigi://admin:{FRIGATE_PASSWORD}@10.0.0.5",
        }.items():
            with self.subTest(way):
                saved = _settings([source])
                streams = add_talk(saved, "yard", Found(State.FOUND, talk=way), None)
                assert streams is not None
                self.assertEqual(streams, {"yard": [source, speaker]})
                saved["go2rtc"]["streams"] = streams
                self.assertTrue(can_talk(saved, "yard", Found(State.FOUND, talk=way)))

    def test_scrambles_passwords_like_the_app(self) -> None:
        # the one that many routers of TP-Link have as well
        self.assertEqual(_scramble_vigi("admin"), "WaQ7xbhc9TefbwK")


class TestShare(unittest.TestCase):
    def _share(self, inputs: list[dict], streams: dict | None = None) -> tuple:
        return share(
            {
                "go2rtc": {"streams": streams or {}},
                "cameras": {"yard": {"ffmpeg": {"inputs": inputs}}},
            },
            "yard",
        )

    def test_uses_the_stream_that_is_there(self) -> None:
        source = "rtsp://u:p@10.0.0.5/live"
        streams = {"hd": [f"{source}#backchannel=0", source]}
        inputs, needed = self._share([{"path": source, "roles": ["record"]}], streams)
        self.assertEqual(
            inputs,
            {
                "0": {
                    "path": "rtsp://127.0.0.1:8554/hd",
                    "input_args": "preset-rtsp-restream",
                }
            },
        )
        self.assertEqual(needed, streams)

    def test_makes_a_stream_for_each_video(self) -> None:
        inputs, needed = self._share(
            [
                {"path": "rtsp://u:a#b/@10.0.0.5/1", "roles": ["record"]},
                {"path": "rtsp://u:{FRIGATE_PW}@10.0.0.5/2", "roles": ["detect"]},
            ],
            # changed on the way, so it isn't the same
            {"yard": ["rtsp://u:p@10.0.0.5/1#video=h264"]},
        )
        self.assertEqual(
            needed,
            {
                # any character works for ffmpeg, but not for go2rtc
                "yard_2": ["rtsp://u:a%23b%2F@10.0.0.5/1#backchannel=0"],
                "yard_sub": ["rtsp://u:{FRIGATE_PW}@10.0.0.5/2#backchannel=0"],
            },
        )
        self.assertEqual(
            [one["path"].rpartition("/")[2] for one in inputs.values()], list(needed)
        )

    def test_leaves_what_go2rtc_can_not_do(self) -> None:
        for one in (
            {"path": "rtsp://127.0.0.1:8554/yard"},
            {"path": "http://10.0.0.5/picture.jpg"},
            {"path": "/media/clip.mp4"},
            {"path": "rtsp://10.0.0.5/live", "input_args": "preset-rtsp-udp"},
        ):
            with self.subTest(one):
                self.assertEqual(self._share([one]), ({}, {}))


class TestSound(unittest.IsolatedAsyncioTestCase):
    async def _measure(self, *arguments: str) -> list[dict]:
        ffmpeg = shutil.which("ffmpeg")

        if ffmpeg is None:
            self.skipTest("There's no ffmpeg here")

        return [json.loads(line) async for line in measure(ffmpeg, *arguments, 1.0)]  # type: ignore[arg-type]

    async def test_measures_how_loud_it_is(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "sound.wav")

            with wave.open(path, "wb") as file:
                file.setparams((1, 2, 8000, 0, "NONE", ""))
                tone = np.sin(np.arange(8000) * 0.5) * 3276.7
                file.writeframes(tone.astype(np.int16).tobytes())

            lines = await self._measure(path)

        self.assertEqual(len(lines), 11)
        self.assertEqual(lines[-1], {"state": "done"})
        # a tenth of what's possible, and it's a sine
        for line in lines[:-1]:
            self.assertAlmostEqual(line["level"], -23, delta=1)

    async def test_nobody_there(self) -> None:
        self.assertEqual(
            await self._measure("/nowhere.wav"), [{"state": "unreachable"}]
        )

    def test_silence(self) -> None:
        self.assertEqual(level_of(bytes(200)), SILENCE)
        # a constant voltage isn't sound
        self.assertEqual(level_of(np.full(100, 900, np.int16).tobytes()), SILENCE)
