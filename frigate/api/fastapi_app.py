import asyncio
import logging
import re
import threading
from collections.abc import Mapping
from contextlib import asynccontextmanager
from multiprocessing.queues import Queue
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from joserfc.jwk import OctKey
from playhouse.sqliteq import SqliteQueueDatabase
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from starlette.routing import WebSocketRoute
from starlette_context import middleware, plugins
from starlette_context.plugins import Plugin

from frigate.api import (
    analytics,
    auth,
    browser_detection,
    builder,
    camera,
    camera_finder,
    camera_history,
    camera_remote,
    chat,
    classification,
    claude,
    debug_replay,
    event,
    export,
    genai_jobs,
    habits,
    hardware,
    home_assistant,
    local_mode,
    media,
    messages,
    modal_gpu,
    model_library,
    motion_search,
    names,
    notices,
    notification,
    objects,
    packages,
    people,
    picture_search,
    plates,
    preview,
    record,
    recording_place,
    review,
    second_disk,
    second_look,
    smooth_video,
    sounds,
    tune_up,
)
from frigate.api import app as main_app
from frigate.api.assistants import router as assistants_router
from frigate.api.auth import get_jwt_secret, limiter, require_admin_by_default
from frigate.api.federation import router as federation_router
from frigate.api.health import router as health_router
from frigate.api.mcp import router as mcp_router
from frigate.api.vpn import router as vpn_router
from frigate.api.webauthn import router as webauthn_router
from frigate.browser_detection.hub import DeviceHub
from frigate.browser_detection.trial import ServerTrial
from frigate.comms.dispatcher import Dispatcher
from frigate.comms.event_metadata_updater import (
    EventMetadataPublisher,
)
from frigate.config import FrigateConfig
from frigate.config.camera.updater import CameraConfigUpdatePublisher
from frigate.config.holder import ConfigHolder
from frigate.config.profile_manager import ProfileManager
from frigate.debug_replay import DebugReplayManager, debug_replay_auto_stop_watchdog
from frigate.embeddings import EmbeddingsContext
from frigate.genai import GenAIClientManager
from frigate.habits.keeper import HabitKeeper
from frigate.modal_gpu.listening import ModalListener
from frigate.modal_gpu.runner import ModalRunner
from frigate.model_library.library import ModelLibrary
from frigate.notices.registry import NoticeRegistry
from frigate.parcels.recognizer import PackageRecognizer
from frigate.people.recognizer import Recognizer
from frigate.pictures.describer import PictureDescriber
from frigate.plates.recognizer import PlateRecognizer
from frigate.ptz.onvif import OnvifController
from frigate.second_look.jobs import SecondLook
from frigate.second_look.kaggle import KaggleRunner
from frigate.second_look.time_shift import TimeShifts
from frigate.sounds.keeper import SoundKeeper
from frigate.sounds.recognizer import SoundRecognizer
from frigate.stats.emitter import StatsEmitter
from frigate.storage import StorageMaintainer
from frigate.tune_up.overview import TuneUp

logger = logging.getLogger(__name__)


def check_csrf(request: Request) -> bool:
    if request.method in ["GET", "HEAD", "OPTIONS", "TRACE"]:
        return True
    if "origin" in request.headers and "x-csrf-token" not in request.headers:
        return False

    return True


# Used to retrieve the remote-user header: https://starlette-context.readthedocs.io/en/latest/plugins.html#easy-mode
class RemoteUserPlugin(Plugin):
    key = "Remote-User"


async def run_startup_checks(app: FastAPI) -> None:
    try:
        from frigate.startup_check import StartupChecker, overall_status

        checker = StartupChecker(config=app.frigate_config, db=app.state.database)
        raw = await checker.run_all()
        checks = {name: result.as_dict() for name, result in raw.items()}
        app.state.health_checks = checks
        status = overall_status(checks)
        problems = ". ".join(
            v["message"] for v in checks.values() if v["status"] != "pass"
        )
        if status == "critical":
            logger.error("Something keeps Frigate from working: %s", problems)
        elif status == "degraded":
            logger.warning("Frigate works, but should be looked at: %s", problems)
        else:
            logger.info("Startup checks PASSED — all %d checks healthy", len(checks))
    except Exception as exc:
        logger.error("Startup check runner error: %s", exc)


def create_fastapi_app(
    frigate_config: FrigateConfig,
    database: SqliteQueueDatabase,
    embeddings: EmbeddingsContext | None,
    detected_frames_processor,
    storage_maintainer: StorageMaintainer | None,
    onvif: OnvifController,
    stats_emitter: StatsEmitter,
    event_metadata_updater: EventMetadataPublisher,
    config_publisher: CameraConfigUpdatePublisher,
    replay_manager: DebugReplayManager,
    dispatcher: Dispatcher | None = None,
    profile_manager: ProfileManager | None = None,
    enforce_default_admin: bool = True,
    config_holder: ConfigHolder | None = None,
    notice_registry: NoticeRegistry | None = None,
    habit_keeper: HabitKeeper | None = None,
    detection_queues: Mapping[str, "Queue[Any]"] | None = None,
):
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        logger.info("FastAPI started")
        background = [
            asyncio.create_task(
                debug_replay_auto_stop_watchdog(
                    replay_manager, lambda: app.frigate_config, config_publisher
                )
            ),
            # cached for /api/health/ready; runs in the background so slow
            # checks never delay the API coming up
            asyncio.create_task(run_startup_checks(app)),
            asyncio.create_task(app.device_hub.run()),
        ]
        app.kaggle.start()
        app.modal.start()
        app.sound_keeper.start()
        app.modal_listener.start()
        app.model_library.store.clean_up()
        yield
        app.kaggle.close()
        app.modal_listener.close()
        app.modal.close()
        app.sound_keeper.close()
        app.model_library.close()
        for task in background:
            task.cancel()

    logger.info("Starting FastAPI app")
    app = FastAPI(
        debug=False,
        lifespan=lifespan,
        swagger_ui_parameters={"apisSorter": "alpha", "operationsSorter": "alpha"},
        dependencies=[Depends(require_admin_by_default())]
        if enforce_default_admin
        else [],
    )

    # update the request_address with the x-forwarded-for header from nginx
    # https://starlette-context.readthedocs.io/en/latest/plugins.html#forwarded-for
    app.add_middleware(
        middleware.ContextMiddleware,
        plugins=(plugins.ForwardedForPlugin(),),
    )

    # Middleware to connect to DB before and close connection after request
    # https://github.com/fastapi/full-stack-fastapi-template/issues/224#issuecomment-737423886
    # https://fastapi.tiangolo.com/tutorial/middleware/#before-and-after-the-response
    @app.middleware("http")
    async def frigate_middleware(request: Request, call_next):
        # Before request
        if not check_csrf(request):
            return JSONResponse(
                content={"success": False, "message": "Missing CSRF header"},
                status_code=401,
            )

        # it's opened by the first query, and most requests do these in other threads
        response = await call_next(request)

        # After request https://stackoverflow.com/a/75487519
        if not database.is_closed():
            database.close()
        return response

    # Expose the database on app.state so health checks can reach it without
    # going through the request middleware (which opens/closes per-request).
    app.state.database = database
    app.state.health_checks = None
    app.state.health_timestamp = None

    # Rate limiter (used for login endpoint)
    if frigate_config.auth.failed_login_rate_limit is None:
        limiter.enabled = False
    else:
        auth.rateLimiter.set_limit(frigate_config.auth.failed_login_rate_limit)

    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
    app.add_middleware(SlowAPIMiddleware)

    # Routes
    # Order of include_router matters: https://fastapi.tiangolo.com/tutorial/path-params/#order-matters
    app.include_router(analytics.router)
    app.include_router(auth.router)
    app.include_router(camera.router)
    app.include_router(chat.router)
    app.include_router(mcp_router)
    app.include_router(assistants_router)
    app.include_router(browser_detection.router)
    app.router.routes.append(
        WebSocketRoute("/browser_detection/work", browser_detection.work_for_server)
    )
    app.include_router(second_look.router)
    app.include_router(smooth_video.router)
    app.include_router(modal_gpu.router)
    app.include_router(model_library.router)
    app.include_router(messages.router)
    app.include_router(builder.router)
    app.include_router(claude.router)
    app.include_router(genai_jobs.router)
    app.include_router(recording_place.router)
    app.include_router(camera_finder.router)
    app.include_router(camera_history.router)
    app.include_router(camera_remote.router)
    app.include_router(camera_remote.sound_router)
    app.include_router(home_assistant.router)
    app.include_router(second_disk.router)
    app.include_router(local_mode.router)
    app.include_router(tune_up.router)
    app.include_router(habits.router)
    app.include_router(classification.router)
    app.include_router(review.router)
    app.include_router(main_app.router)
    app.include_router(preview.router)
    app.include_router(notification.router)
    app.include_router(export.router)
    app.include_router(hardware.router)
    app.include_router(notices.router)
    app.include_router(event.router)
    app.include_router(names.router)
    app.include_router(people.router)
    app.include_router(plates.router)
    app.include_router(packages.router)
    app.include_router(picture_search.router)
    app.include_router(sounds.router)
    # before media: its "/{camera_name}" feed route would swallow GET /health
    app.include_router(health_router)
    app.include_router(media.router)
    app.include_router(motion_search.router)
    app.include_router(record.router)
    app.include_router(objects.router)
    app.include_router(debug_replay.router)
    app.include_router(webauthn_router)
    app.include_router(federation_router)
    app.include_router(vpn_router)
    # App Properties
    app.frigate_config = frigate_config
    # snapshot the port nginx bound at startup, the live config can be swapped
    app.auth_internal_port = frigate_config.networking.listen.internal_port
    app.genai_manager = GenAIClientManager(frigate_config)
    app.embeddings = embeddings
    app.detected_frames_processor = detected_frames_processor
    app.storage_maintainer = storage_maintainer
    app.camera_error_image = None
    app.onvif = onvif
    app.stats_emitter = stats_emitter
    app.notice_registry = notice_registry
    app.event_metadata_updater = event_metadata_updater
    app.config_publisher = config_publisher
    app.replay_manager = replay_manager
    app.dispatcher = dispatcher
    app.profile_manager = profile_manager
    app.config_holder = config_holder
    app.habits = habit_keeper or HabitKeeper(
        lambda: app.frigate_config, threading.Event()
    )
    app.device_hub = DeviceHub(
        lambda: app.frigate_config.browser_detection.do_devices_help,
        not frigate_config.browser_detection.on_server,
        lambda: app.frigate_config.browser_detection.order,
        lambda camera: app.model_library.models_for(camera),
    )
    app.server_trial = ServerTrial(
        lambda: app.frigate_config,
        detection_queues if frigate_config.browser_detection.on_server else None,
    )
    app.remote_finder = camera_remote.RemoteFinder()
    time_shifts = TimeShifts()
    app.second_look = SecondLook(app.habits, time_shifts)
    app.recognizer = Recognizer(
        time_shifts,
        lambda changed: people.announce(
            changed, app.event_metadata_updater, app.dispatcher
        ),
        lambda id, is_stranger: people.announce_stranger(
            id, is_stranger, app.event_metadata_updater
        ),
    )
    app.plate_recognizer = PlateRecognizer(
        time_shifts,
        lambda changed: plates.announce(
            changed, app.event_metadata_updater, app.dispatcher
        ),
    )
    app.package_recognizer = PackageRecognizer(
        time_shifts,
        lambda ids: packages.announce(ids, app.event_metadata_updater, app.dispatcher),
    )
    app.picture_describer = PictureDescriber(
        lambda ids: picture_search.announce(ids, app.event_metadata_updater)
    )
    app.sound_keeper = SoundKeeper(lambda: app.frigate_config)
    app.sound_recognizer = SoundRecognizer(app.sound_keeper.take)
    app.kaggle = KaggleRunner(app.second_look, lambda: app.frigate_config)

    def count_looks() -> float:
        # another process keeps these values
        return int(app.device_hub.is_wanted) + sum(
            camera.detection_fps.value + camera.device_detection_fps.value
            for camera in list(stats_emitter.stats_tracking["camera_metrics"].values())
        )

    app.modal = ModalRunner(
        app.device_hub,
        app.second_look,
        app.recognizer,
        app.plate_recognizer,
        app.package_recognizer,
        app.picture_describer,
        lambda: app.frigate_config,
        count_looks,
    )
    app.modal_listener = ModalListener(app.modal, app.sound_recognizer)
    app.model_library = ModelLibrary(lambda: app.frigate_config, app.modal)
    app.modal.find_library = app.model_library.find_used
    app.tune_up = TuneUp()

    if frigate_config.auth.enabled:
        secret = get_jwt_secret()
        key_bytes = None
        if isinstance(secret, str):
            # If the secret looks like hex (e.g., generated by secrets.token_hex), use raw bytes
            if len(secret) % 2 == 0 and re.fullmatch(r"[0-9a-fA-F]+", secret or ""):
                try:
                    key_bytes = bytes.fromhex(secret)
                except ValueError:
                    key_bytes = secret.encode("utf-8")
            else:
                key_bytes = secret.encode("utf-8")
        elif isinstance(secret, (bytes, bytearray)):
            key_bytes = bytes(secret)
        else:
            key_bytes = str(secret).encode("utf-8")

        app.jwt_token = OctKey.import_key(key_bytes)
        app.user_sessions = auth.load_user_sessions()
    else:
        app.jwt_token = None
        app.user_sessions = {}

    return app
