import os
import subprocess as sp
import unittest

from frigate.config import FrigateConfig
from frigate.config.camera.ffmpeg import FFMPEG_INPUT_ARGS_DEFAULT, FfmpegConfig
from frigate.ffmpeg_presets import (
    CLOCK_JUMP_FILTER,
    CLOCK_JUMP_LOG,
    PRESETS_HW_ACCEL_SCALE,
    parse_preset_hardware_acceleration_scale,
    parse_preset_input,
)


class TestFfmpegPresets(unittest.TestCase):
    def setUp(self):
        self.default_ffmpeg = {
            "mqtt": {"host": "mqtt"},
            "cameras": {
                "back": {
                    "ffmpeg": {
                        "inputs": [
                            {
                                "path": "rtsp://10.0.0.1:554/video",
                                "roles": ["detect"],
                            }
                        ],
                        "output_args": {
                            "detect": "-f rawvideo -pix_fmt yuv420p",
                            "record": "-f segment -segment_time 10 -segment_format mp4 -reset_timestamps 1 -strftime 1 -c copy -an",
                        },
                    },
                    "detect": {
                        "height": 1080,
                        "width": 1920,
                        "fps": 5,
                    },
                    "record": {
                        "enabled": True,
                    },
                    "name": "back",
                }
            },
        }

    def test_default_ffmpeg(self):
        FrigateConfig(**self.default_ffmpeg)

    def test_ffmpeg_hwaccel_preset(self):
        self.default_ffmpeg["cameras"]["back"]["ffmpeg"]["hwaccel_args"] = (
            "preset-rpi-64-h264"
        )
        frigate_config = FrigateConfig(**self.default_ffmpeg)
        assert "preset-rpi-64-h264" not in (
            " ".join(frigate_config.cameras["back"].ffmpeg_cmds[0]["cmd"])
        )
        assert "-c:v:1 h264_v4l2m2m" in (
            " ".join(frigate_config.cameras["back"].ffmpeg_cmds[0]["cmd"])
        )

    def test_ffmpeg_hwaccel_apple_preset_decodes_every_stream(self):
        self.default_ffmpeg["cameras"]["back"]["ffmpeg"]["hwaccel_args"] = (
            "preset-apple-silicon-h265"
        )
        frigate_config = FrigateConfig(**self.default_ffmpeg)
        cmd = " ".join(frigate_config.cameras["back"].ffmpeg_cmds[0]["cmd"])
        assert "-c:v hevc_v4l2m2m" in cmd
        assert "-c:v:1" not in cmd
        assert "scale=1920:1080" in cmd

    def test_ffmpeg_hwaccel_not_preset(self):
        self.default_ffmpeg["cameras"]["back"]["ffmpeg"]["hwaccel_args"] = (
            "-other-hwaccel args"
        )
        frigate_config = FrigateConfig(**self.default_ffmpeg)
        assert "-other-hwaccel args" in (
            " ".join(frigate_config.cameras["back"].ffmpeg_cmds[0]["cmd"])
        )

    def test_ffmpeg_hwaccel_scale_preset(self):
        self.default_ffmpeg["cameras"]["back"]["ffmpeg"]["hwaccel_args"] = (
            "preset-nvidia-h264"
        )
        self.default_ffmpeg["cameras"]["back"]["detect"] = {
            "height": 1920,
            "width": 2560,
            "fps": 10,
        }
        frigate_config = FrigateConfig(**self.default_ffmpeg)
        assert "preset-nvidia-h264" not in (
            " ".join(frigate_config.cameras["back"].ffmpeg_cmds[0]["cmd"])
        )
        assert "fps=10,scale_cuda=w=2560:h=1920,hwdownload,format=nv12" in (
            " ".join(frigate_config.cameras["back"].ffmpeg_cmds[0]["cmd"])
        )

    def test_default_ffmpeg_input_arg_preset(self):
        frigate_config = FrigateConfig(**self.default_ffmpeg)

        self.default_ffmpeg["cameras"]["back"]["ffmpeg"]["input_args"] = (
            "preset-rtsp-generic"
        )
        frigate_preset_config = FrigateConfig(**self.default_ffmpeg)
        assert (
            # Ignore global and user_agent args in comparison
            frigate_preset_config.cameras["back"].ffmpeg_cmds[0]["cmd"]
            == frigate_config.cameras["back"].ffmpeg_cmds[0]["cmd"]
        )

    def test_ffmpeg_input_preset(self):
        self.default_ffmpeg["cameras"]["back"]["ffmpeg"]["input_args"] = (
            "preset-rtmp-generic"
        )
        frigate_config = FrigateConfig(**self.default_ffmpeg)
        assert "preset-rtmp-generic" not in (
            " ".join(frigate_config.cameras["back"].ffmpeg_cmds[0]["cmd"])
        )
        assert (" ".join(parse_preset_input("preset-rtmp-generic", 5))) in (
            " ".join(frigate_config.cameras["back"].ffmpeg_cmds[0]["cmd"])
        )

    def test_ffmpeg_input_args_as_string(self):
        # Strip user_agent args here to avoid handling quoting issues
        defaultArgsList = parse_preset_input(FFMPEG_INPUT_ARGS_DEFAULT, 5)[2::]
        argsString = " ".join(defaultArgsList) + ' -some "arg with space"'
        argsList = defaultArgsList + ["-some", "arg with space"]
        self.default_ffmpeg["cameras"]["back"]["ffmpeg"]["input_args"] = argsString
        frigate_config = FrigateConfig(**self.default_ffmpeg)
        assert set(argsList).issubset(
            frigate_config.cameras["back"].ffmpeg_cmds[0]["cmd"]
        )

    def test_ffmpeg_input_not_preset(self):
        self.default_ffmpeg["cameras"]["back"]["ffmpeg"]["input_args"] = "-some inputs"
        frigate_config = FrigateConfig(**self.default_ffmpeg)
        assert "-some inputs" in (
            " ".join(frigate_config.cameras["back"].ffmpeg_cmds[0]["cmd"])
        )

    def test_ffmpeg_output_record_preset(self):
        self.default_ffmpeg["cameras"]["back"]["ffmpeg"]["output_args"]["record"] = (
            "preset-record-generic-audio-aac"
        )
        frigate_config = FrigateConfig(**self.default_ffmpeg)
        assert "preset-record-generic-audio-aac" not in (
            " ".join(frigate_config.cameras["back"].ffmpeg_cmds[0]["cmd"])
        )
        assert "-c:v copy -c:a aac" in (
            " ".join(frigate_config.cameras["back"].ffmpeg_cmds[0]["cmd"])
        )

    def test_ffmpeg_output_record_not_preset(self):
        self.default_ffmpeg["cameras"]["back"]["ffmpeg"]["output_args"]["record"] = (
            "-some output -segment_time 10"
        )
        frigate_config = FrigateConfig(**self.default_ffmpeg)
        assert "-some output" in (
            " ".join(frigate_config.cameras["back"].ffmpeg_cmds[0]["cmd"])
        )


class TestClockJumpFilter(unittest.TestCase):
    def test_every_fps_filter_is_guarded(self):
        for preset, scale in PRESETS_HW_ACCEL_SCALE.items():
            with self.subTest(preset=preset):
                args = parse_preset_hardware_acceleration_scale(
                    preset, ["-f", "rawvideo"], 5, 640, 360
                )

                self.assertEqual(args[:2], ["-r", "5"])
                self.assertEqual(args[-2:], ["-f", "rawvideo"])

                if "fps=" in scale:
                    self.assertTrue(args[3].startswith(f"{CLOCK_JUMP_FILTER},fps=5,"))
                else:
                    self.assertNotIn("setpts", " ".join(args))

    @unittest.skipUnless(
        os.path.exists(FfmpegConfig().ffmpeg_path), "needs the bundled ffmpeg"
    )
    def test_ffmpeg_bridges_clock_jumps(self):
        """Six seconds of video give 30 frames at 5 fps, whatever the clock does."""
        args = parse_preset_hardware_acceleration_scale(
            None, ["-f", "rawvideo", "-pix_fmt", "yuv420p", "pipe:"], 5, 32, 32
        )
        detect_filter = args.index("-vf") + 1

        for jump, frames in ((0, 30), (7200, 30), (-7200, 30), (12, 90)):
            with self.subTest(jump=jump):
                clock = f"setpts='PTS+(9000+gte(N,30)*{jump})/TB'"
                output = args.copy()
                output[detect_filter] = f"{clock},{args[detect_filter]}"
                result = sp.run(
                    [FfmpegConfig().ffmpeg_path, "-hide_banner"]
                    + "-loglevel warning -f rawvideo -pix_fmt yuv420p".split()
                    + "-s 64x64 -r 10 -i pipe:".split()
                    + output,
                    input=bytes(64 * 64 * 3 // 2 * 60),
                    capture_output=True,
                    timeout=30,
                )
                logged = [
                    round(float(match[1]))
                    for line in result.stderr.decode().splitlines()
                    if (match := CLOCK_JUMP_LOG.fullmatch(line))
                ]

                self.assertEqual(len(result.stdout) / (32 * 32 * 3 // 2), frames)
                self.assertEqual(logged, [jump] if abs(jump) > 30 else [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
