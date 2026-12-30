"""Where cameras have their video, by make. Nobody has to look that up."""

from collections.abc import Iterator

# The sharpest one of each make first, then the smaller ones
OF_MAKE: dict[str, tuple[str, ...]] = {
    "tplink": ("/stream1", "/stream2"),
    "hikvision": (
        "/Streaming/Channels/101",
        "/Streaming/Channels/102",
        "/Streaming/Channels/103",
        # Uniview
        "/media/video1",
        "/media/video2",
    ),
    "dahua": tuple(f"/cam/realmonitor?channel=1&subtype={i}" for i in range(3)),
    "reolink": (
        "/Preview_01_main",
        "/Preview_01_sub",
        "/h264Preview_01_main",
        "/h264Preview_01_sub",
    ),
    "axis": (
        "/axis-media/media.amp",
        "/axis-media/media.amp?resolution=1280x720",
        "/axis-media/media.amp?resolution=640x360",
    ),
    "foscam": ("/videoMain", "/videoSub"),
    "ubiquiti": ("/live/ch0", "/live/ch1", "/live/ch00_0", "/live/ch01_0"),
}

# Those that many makes without a name use
COMMON = (
    "/live",
    "/11",
    "/12",
    "/live/main",
    "/live/sub",
    "/live/ch00_1",
    "/ch0_0.h264",
    "/ch0_1.h264",
    "/onvif1",
    "/onvif2",
    "/live.sdp",
    "/live0",
    "/live1",
    "/h264",
    "/profile1/media.smp",
    "/profile2/media.smp",
    "/media.amp",
    "/video1",
    "/video2",
    "/unicast",
    "/",
)

# What Reolink offers over HTTP, which is steadier than its RTSP
REOLINK_HTTP = tuple(
    f"/flv?port=1935&app=bcs&stream=channel0_{name}.bcs"
    for name in ("main", "ext", "sub")
)


def guess(make: str | None) -> Iterator[str]:
    """Get the addresses of all other makes, then the common ones."""
    for name, paths in OF_MAKE.items():
        if name != make:
            yield from paths

    yield from COMMON
