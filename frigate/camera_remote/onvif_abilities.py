"""Asks a camera over ONVIF what it can do."""

from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import timedelta
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from onvif import ONVIFCamera
from zeep.exceptions import Fault, TransportError

# seconds that a camera's clock may be off
EXACT_TIME = 5


class WrongLogin(Exception):
    """The camera wants another name or password."""


@dataclass(frozen=True)
class Abilities:
    """What a camera can do besides sending video."""

    make: str
    model: str
    turns: bool
    zooms: bool
    focuses: bool
    # how many places it has saved to go to
    presets: int
    speaker: bool
    microphone: bool
    # it wants the password as it is, not scrambled
    plain_password: bool = False
    # its clock is so far off that it takes our time for an old login
    wrong_time: bool = False

    @property
    def is_movable(self) -> bool:
        return self.turns or self.zooms


async def get_abilities(host: str, port: int, user: str, password: str) -> Abilities:
    """Log in at a camera, and ask what it can do.

    Raises:
        WrongLogin: It doesn't let in anybody with this login
    """
    camera, about, profiles = await _log_in(host, port, user, password)

    try:
        moving = [
            profile.PTZConfiguration
            for profile in profiles
            if getattr(profile, "PTZConfiguration", None)
        ]
        turns = any(c.DefaultContinuousPanTiltVelocitySpace for c in moving)
        zooms = any(c.DefaultContinuousZoomVelocitySpace for c in moving)
        presets: Any = None

        if turns or zooms:
            # some have settings for motors that they don't have
            nodes = await _try(_ask(camera, "ptz", "GetNodes"))

            if nodes:
                spaces = [n.SupportedPTZSpaces for n in nodes if n.SupportedPTZSpaces]
                turns &= any(s.ContinuousPanTiltVelocitySpace for s in spaces)
                zooms &= any(s.ContinuousZoomVelocitySpace for s in spaces)

            token = next(p.token for p in profiles if p.PTZConfiguration)
            presets = await _try(
                _ask(camera, "ptz", "GetPresets", {"ProfileToken": token})
            )

        return Abilities(
            make=str(getattr(about, "Manufacturer", None) or ""),
            model=str(getattr(about, "Model", None) or ""),
            turns=bool(turns),
            zooms=bool(zooms),
            focuses=await _can_focus(camera),
            presets=len(presets or []),
            speaker=bool(await _try(_ask(camera, "media", "GetAudioOutputs"))),
            microphone=bool(await _try(_ask(camera, "media", "GetAudioSources"))),
            plain_password=not camera.encrypt,
            wrong_time=abs(camera.dt_diff or timedelta())
            > timedelta(seconds=EXACT_TIME),
        )
    finally:
        await camera.close()


async def _log_in(
    host: str, port: int, user: str, password: str
) -> tuple[ONVIFCamera, Any, list[Any]]:
    spec = find_spec("onvif")
    assert spec is not None and spec.origin is not None
    refused: Exception | None = None

    # cameras don't agree on how to send the password
    for encrypt in (True, False):
        camera = ONVIFCamera(
            host,
            port,
            user,
            password,
            wsdl_dir=str(Path(spec.origin).parent / "wsdl"),
            encrypt=encrypt,
            # many have the wrong time, with which no login would be right
            adjust_time=True,
        )

        try:
            # Some cameras lock everybody out after a few wrong passwords, so one
            # question has to be enough to find out
            await camera.get_capabilities()
            about = await _ask(camera, "devicemgmt", "GetDeviceInformation")
            await camera.update_xaddrs()
            return camera, about, await _ask(camera, "media", "GetProfiles") or []
        except (Fault, TransportError) as e:
            await camera.close()
            refused = e

            if isinstance(e, TransportError) and e.status_code not in (400, 401, 403):
                raise
        except BaseException:
            await camera.close()
            raise

    raise WrongLogin from refused


async def _ask(
    camera: ONVIFCamera, service: str, question: str, details: Any = None
) -> Any:
    door = await getattr(camera, f"create_{service}_service")()
    ask = getattr(door, question)
    return await (ask(details) if details else ask())


async def _try(answer: Awaitable[Any]) -> Any:
    """Get an answer, None if the camera doesn't understand the question."""
    try:
        return await answer
    except (TimeoutError, OSError):
        raise
    except Exception:
        return None


async def _can_focus(camera: ONVIFCamera) -> bool:
    sources = await _try(_ask(camera, "media", "GetVideoSources"))

    if not sources:
        return False

    settings = await _try(
        _ask(
            camera,
            "imaging",
            "GetImagingSettings",
            {"VideoSourceToken": sources[0].token},
        )
    )
    return bool(getattr(settings, "Focus", None))
