"""Finding out whether a camera moves and talks, and what that needs in the settings."""

import unittest
from unittest.mock import patch

from frigate.camera_remote import (
    Address,
    Found,
    Login,
    State,
    TalkWay,
    add_talk,
    can_talk,
    find,
    get_address,
    get_sources,
)
from frigate.test.fake_remote_camera import RemoteCamera

HOST = "127.0.0.2"
LOGIN = Login("admin", "pass word")


class TestFind(unittest.IsolatedAsyncioTestCase):
    async def _find(self, camera: RemoteCamera, login: Login = LOGIN) -> Found:
        self.addCleanup(camera.stop)
        source = f"rtsp://admin:pass%20word@{HOST}:{camera.rtsp_port}/live#video=h264"

        with patch("frigate.camera_remote.ONVIF_PORTS", (camera.onvif_port,)):
            return await find(Address(HOST, login), [source])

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

        with patch("frigate.camera_remote.ONVIF_PORTS", (camera.onvif_port,)):
            found = await find(Address(HOST, LOGIN), [])

        self.assertEqual(found, Found(State.SILENT))


def _settings(sources: list[str], path: str = "rtsp://127.0.0.1:8554/yard") -> dict:
    return {
        "go2rtc": {"streams": {"yard": sources}},
        "cameras": {"yard": {"ffmpeg": {"inputs": [{"path": path}]}}},
    }


class TestSettings(unittest.TestCase):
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
                self.assertEqual(can_talk(_settings([source]), "yard"), is_on)

    def test_adds_a_way_to_talk(self) -> None:
        source = "rtsp://me:pw@10.0.0.5/s1"
        saved = _settings([f"{source}#backchannel=0"])
        streams = add_talk(saved, "yard", TalkWay.RTSP, None)
        self.assertEqual(streams, {"yard": [f"{source}#backchannel=0", source]})
        assert streams is not None
        saved["go2rtc"]["streams"] = streams
        self.assertTrue(can_talk(saved, "yard"))

    def test_makes_a_stream_if_there_is_none(self) -> None:
        source = "rtsp://me:pw@10.0.0.5/s1"
        saved = _settings([], source)
        del saved["go2rtc"]
        self.assertEqual(
            add_talk(saved, "yard", TalkWay.RTSP, None),
            {"yard": [f"{source}#backchannel=0", source]},
        )

    def test_talks_to_the_camera_and_not_to_what_is_in_between(self) -> None:
        source = "rtsp://me:pw@10.0.0.5/s1#backchannel=0"
        saved = _settings(["rtsp://10.0.0.9/copy#backchannel=0", source])
        streams = add_talk(saved, "yard", TalkWay.RTSP, None)
        assert streams is not None
        self.assertEqual(streams["yard"][-1], "rtsp://me:pw@10.0.0.5/s1")

    def test_uses_the_password_of_the_app(self) -> None:
        source = "rtsp://me:pw@10.0.0.5/stream1"
        saved = _settings([source, "tapo://old@10.0.0.5"])
        self.assertEqual(
            add_talk(saved, "yard", TalkWay.TAPO, "a/b#c"),
            {"yard": [source, "tapo://a%2Fb%23c@10.0.0.5"]},
        )
        self.assertIsNone(add_talk(saved, "yard", TalkWay.TAPO, None))
