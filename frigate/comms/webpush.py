"""Handle sending notifications for Frigate via Firebase."""

import datetime
import ipaddress
import json
import logging
import os
import queue
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from multiprocessing.synchronize import Event as MpEvent
from typing import Any, cast
from urllib.parse import urlparse

import requests
from py_vapid import Vapid01
from pywebpush import WebPusher
from titlecase import titlecase

from frigate.comms.base_communicator import Communicator
from frigate.comms.config_updater import ConfigSubscriber
from frigate.config import FrigateConfig
from frigate.config.auth import AuthConfig
from frigate.config.camera.notification import NOTIFICATION_TTL_SECONDS
from frigate.config.camera.updater import (
    CameraConfigUpdateEnum,
    CameraConfigUpdateSubscriber,
)
from frigate.const import BASE_DIR, CONFIG_DIR
from frigate.habits.keeper import HabitKeeper, tell
from frigate.messages.channels import (
    Message,
    NotSent,
    Suspended,
    Trouble,
    explain,
    is_accepted,
)
from frigate.models import User
from frigate.sounds.kinds import get_name, is_alarm

logger = logging.getLogger(__name__)


@dataclass
class PushNotification:
    user: str
    payload: dict[str, Any]
    title: str
    message: str
    direct_url: str = ""
    image: str = ""
    notification_type: str = "alert"
    ttl: int = 0


# Push endpoints are opaque URLs but stay well under this in practice
MAX_ENDPOINT_LENGTH = 2048

# Suffixes that only ever resolve on the local network
INTERNAL_HOST_SUFFIXES = (".local", ".localdomain", ".internal", ".home.arpa")

# how often stored subscriptions are re-read while notifications are being sent
SUBSCRIPTION_SYNC_INTERVAL = 5.0

# how long a message waits for a phone that isn't reachable, in seconds
MESSAGE_TTL = 6 * 60 * 60

# what a push service answers if a browser doesn't want any notifications any more
GONE = (404, 410)


def validate_push_endpoint(endpoint: Any) -> str | None:
    """Return a reason the endpoint is unusable, or None when it is valid.

    Subscriptions are issued by the browser vendor's push service, so a valid
    endpoint is always a public https URL. Anything else is either a broken
    registration or an attempt to aim the notification sender somewhere it
    should not reach.
    """
    if not isinstance(endpoint, str) or not endpoint:
        return "endpoint must be a url"

    if len(endpoint) > MAX_ENDPOINT_LENGTH:
        return "endpoint is too long"

    try:
        parsed = urlparse(endpoint)
        port = parsed.port
    except ValueError:
        return "endpoint is not a valid url"

    if parsed.scheme != "https":
        return "endpoint must use https"

    if parsed.username or parsed.password:
        return "endpoint must not include credentials"

    if port is not None and port != 443:
        return "endpoint must use the default https port"

    hostname = parsed.hostname

    if not hostname:
        return "endpoint must include a hostname"

    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        address = None

    if address is not None:
        # A push service is never reachable at an address only this network can
        # route, so anything non-global is a misconfiguration at best
        if not address.is_global:
            return "endpoint must not use a private address"
    elif hostname == "localhost" or "." not in hostname:
        return "endpoint must use a fully qualified hostname"
    elif "" in hostname.split("."):
        return "endpoint hostname must not contain empty labels"
    elif hostname.endswith(INTERNAL_HOST_SUFFIXES):
        return "endpoint must not use an internal hostname"

    # The subscription token lives in the path
    if len(parsed.path) <= 1:
        return "endpoint must include a subscription path"

    return None


class _NoRedirectSession(requests.Session):
    """Session that never follows redirects.

    A push endpoint could otherwise redirect the send to an internal URL.
    """

    def request(self, *args: Any, **kwargs: Any) -> requests.Response:
        kwargs["allow_redirects"] = False
        return super().request(*args, **kwargs)


_push_session = _NoRedirectSession()


def _shorten(text: str, length: int) -> str:
    return text if len(text) <= length else f"{text[: length - 3]}..."


def _vapid_audience(endpoint: str) -> str:
    parsed = urlparse(endpoint)
    return f"{parsed.scheme}://{parsed.netloc}"


def _build_web_pushers(user: str, subs: list[dict[str, Any]]) -> list[WebPusher]:
    """Build pushers for a user's stored subscriptions, skipping unusable ones."""
    pushers: list[WebPusher] = []

    for sub in subs:
        # Stored rows may predate registration validation, so only skip the
        # endpoints that would break building the VAPID audience
        endpoint = sub.get("endpoint") if isinstance(sub, dict) else None

        if not isinstance(endpoint, str):
            logger.warning(
                "Skipping notification subscription for %s: no endpoint", user
            )
            continue

        try:
            hostname = urlparse(endpoint).hostname or ""
        except ValueError:
            logger.warning(
                "Skipping notification subscription for %s: unparsable endpoint", user
            )
            continue

        if "" in hostname.split("."):
            logger.warning(
                "Skipping notification subscription for %s: invalid endpoint host %r",
                user,
                hostname,
            )
            continue

        # WebPusher decodes the stored keys and raises on malformed ones
        try:
            pushers.append(WebPusher(sub, requests_session=_push_session))
        except Exception:
            logger.warning("Skipping invalid notification subscription for %s", user)

    return pushers


def _get_alarms(review: dict[str, Any]) -> frozenset[str]:
    """Get the sounds of a review item that somebody has to know right away."""
    return frozenset(filter(is_alarm, review["data"]["audio"]))


class WebPushClient(Communicator):
    """Frigate wrapper for webpush client."""

    def __init__(
        self, config: FrigateConfig, habits: HabitKeeper, stop_event: MpEvent
    ) -> None:
        self.config = config
        self.habits = habits
        self.stop_event = stop_event
        self.claim_headers: dict[str, dict[str, str]] = {}
        self.refresh: int = 0
        self.web_pushers: dict[str, list[WebPusher]] = {}
        self.expired_subs: dict[str, list[str]] = {}
        self.expired_subs_lock = threading.Lock()
        self.cleanup_lock = threading.Lock()
        self.registration_lock = threading.Lock()
        self.subscription_snapshot: dict[str, list[Any]] = {}
        self.last_subscription_sync: float = float("-inf")
        self.suspended_cameras: dict[str, int] = {
            c.name: 0  # type: ignore[misc]
            for c in self.config.cameras.values()
        }
        self.suspension_broadcaster: Callable[[str, Any, bool], None] | None = None
        self.config_lock = threading.Lock()
        # monotonic times, so a backward wall clock step can't hold every
        # notification in cooldown. -inf means none has been sent yet
        # the last review item of each camera with a notification, and the alarms in it
        self.told_alarms: dict[str, tuple[str, frozenset[str]]] = {}
        self.last_camera_notification_time: dict[str, float] = {
            c.name: float("-inf")  # type: ignore[misc]
            for c in self.config.cameras.values()
        }
        self.last_notification_time: float = float("-inf")
        self.user_cameras: dict[str, set[str]] = {}
        self.notification_queue: queue.Queue[PushNotification] = queue.Queue()
        self.notification_thread: threading.Thread | None = None
        self.suspension_thread: threading.Thread | None = None

        if not self.config.notifications.email:
            logger.warning("Email must be provided for push notifications to be sent.")

        # Pull keys from PEM or generate if they do not exist
        self.vapid = Vapid01.from_file(os.path.join(CONFIG_DIR, "notifications.pem"))

        users: Iterator[dict[str, Any]] = (
            User.select(User.username, User.notification_tokens).dicts().iterator()
        )
        for user in users:
            tokens = user["notification_tokens"] or []
            self.web_pushers[user["username"]] = _build_web_pushers(
                user["username"], tokens
            )
            self.subscription_snapshot[user["username"]] = tokens
        self.last_subscription_sync = time.monotonic()

        # notification and auth config updater
        self.global_config_subscriber = ConfigSubscriber("config/")
        self.config_subscriber = CameraConfigUpdateSubscriber(
            self.config,
            self.config.cameras,
            [CameraConfigUpdateEnum.add, CameraConfigUpdateEnum.notifications],
        )
        self._refresh_user_cameras()

    def subscribe(self, receiver: Callable) -> None:
        """Wrapper for allowing dispatcher to subscribe."""
        pass

    def start(self) -> None:
        self.notification_thread = threading.Thread(
            target=self._process_notifications, daemon=True
        )
        self.notification_thread.start()
        self.suspension_thread = threading.Thread(
            target=self._process_suspensions, daemon=True
        )
        self.suspension_thread.start()

    def _sync_subscriptions(self, force: bool = False) -> None:
        """Pick up subscriptions added or removed since the pushers were built.

        Registration happens in the API process, so without this a browser
        that turns on notifications gets nothing until Frigate restarts.

        Args:
            force: Whether to look again, even if it was done a moment ago
        """
        now = time.monotonic()
        if not force and now - self.last_subscription_sync < SUBSCRIPTION_SYNC_INTERVAL:
            return
        self.last_subscription_sync = now

        try:
            rows: Iterator[dict[str, Any]] = (
                User.select(User.username, User.notification_tokens).dicts().iterator()
            )
            stored = {row["username"]: row["notification_tokens"] or [] for row in rows}
        except Exception as e:
            logger.debug("Could not read notification subscriptions: %s", e)
            return

        if stored == self.subscription_snapshot:
            return

        # build a new map and swap it in, so a sender looping over the old one
        # on another thread is never changed underneath
        pushers = {
            user: (
                self.web_pushers[user]
                if user in self.web_pushers
                and self.subscription_snapshot.get(user) == tokens
                else _build_web_pushers(user, tokens)
            )
            for user, tokens in stored.items()
        }
        self.web_pushers = pushers
        self.subscription_snapshot = stored

        # a new endpoint may need a claim for an audience not signed yet
        self.refresh = 0
        self._refresh_user_cameras()

    def check_registrations(self, force: bool = False) -> None:
        with self.registration_lock:
            self._sync_subscriptions(force)
            self._check_claims()

    def _check_claims(self) -> None:
        # check for valid claim or create new one
        now = datetime.datetime.now().timestamp()
        if len(self.claim_headers) == 0 or self.refresh < now:
            self.refresh = int(
                (datetime.datetime.now() + datetime.timedelta(hours=1)).timestamp()
            )
            endpoints: set[str] = set()

            # get a unique set of push endpoints
            for pushers in self.web_pushers.values():
                for push in pushers:
                    endpoint: str = push.subscription_info["endpoint"]
                    endpoints.add(_vapid_audience(endpoint))

            # create new claim
            for endpoint in endpoints:
                claim = {
                    "sub": f"mailto:{self.config.notifications.email}",
                    "aud": endpoint,
                    "exp": self.refresh,
                }
                self.claim_headers[endpoint] = self.vapid.sign(claim)

    def cleanup_registrations(self) -> None:
        # concurrent cleanups would each restore what the other removed
        with self.cleanup_lock:
            with self.expired_subs_lock:
                expired_subs, self.expired_subs = self.expired_subs, {}

            for user, expired in expired_subs.items():
                user_subs = []

                # get all subscriptions, removing ones that are expired
                stored_user: User | None = User.get_or_none(User.username == user)

                # the user was deleted after the endpoint expired
                if stored_user is None:
                    continue

                for token in stored_user.notification_tokens:
                    if isinstance(token, dict) and token.get("endpoint") in expired:
                        continue

                    user_subs.append(token)

                # overwrite the database and reset web pushers
                User.update(notification_tokens=user_subs).where(
                    User.username == user
                ).execute()

                self.web_pushers[user] = _build_web_pushers(user, user_subs)
                self.subscription_snapshot[user] = user_subs

                logger.info(
                    f"Cleaned up {len(expired)} notification subscriptions for {user}"
                )

    def suspend_notifications(self, camera: str, minutes: int) -> None:
        """Suspend notifications for a specific camera."""
        suspend_until = int(
            (datetime.datetime.now() + datetime.timedelta(minutes=minutes)).timestamp()
        )
        self.suspended_cameras[camera] = suspend_until
        logger.info(
            f"Notifications for {camera} suspended until {datetime.datetime.fromtimestamp(suspend_until).strftime('%Y-%m-%d %H:%M:%S')}"
        )

    def unsuspend_notifications(self, camera: str) -> None:
        """Unsuspend notifications for a specific camera."""
        self.suspended_cameras[camera] = 0
        logger.info(f"Notifications for {camera} unsuspended")

    def is_camera_suspended(self, camera: str) -> bool:
        return datetime.datetime.now().timestamp() <= self.suspended_cameras.get(
            camera, 0
        )

    def set_suspension_broadcaster(
        self, broadcaster: Callable[[str, Any, bool], None]
    ) -> None:
        """Register the callback used to broadcast suspension state changes."""
        self.suspension_broadcaster = broadcaster

    def _process_suspensions(self) -> None:
        while not self.stop_event.wait(1):
            self._clear_expired_suspensions()

    def _clear_expired_suspensions(self) -> None:
        """Reset and broadcast cameras whose suspension window has elapsed."""
        now = datetime.datetime.now().timestamp()
        for camera, suspended_until in list(self.suspended_cameras.items()):
            if suspended_until and now > suspended_until:
                self.unsuspend_notifications(camera)
                if self.suspension_broadcaster is not None:
                    self.suspension_broadcaster(
                        f"{camera}/notifications/suspended", "0", True
                    )

    def _apply_config_updates(self) -> None:
        """Use the current settings, users and cameras."""
        with self.config_lock:
            # check for updated global config (notifications, auth)
            while True:
                config_topic, config_payload = (
                    self.global_config_subscriber.check_for_update()
                )
                if config_topic is None:
                    break
                if config_topic == "config/notifications" and config_payload:
                    self.config.notifications = config_payload
                elif config_topic == "config/auth":
                    if isinstance(config_payload, AuthConfig):
                        self.config.auth = config_payload
                    self._refresh_user_cameras()

            updates = self.config_subscriber.check_for_updates()

            if "add" in updates:
                for camera in updates["add"]:
                    self.suspended_cameras[camera] = 0
                    self.last_camera_notification_time[camera] = float("-inf")

                self._refresh_user_cameras()

    def publish(self, topic: str, payload: Any, retain: bool = False) -> None:
        """Wrapper for publishing when client is in valid state."""
        self._apply_config_updates()

        if topic == "reviews":
            decoded = json.loads(payload)
            camera = decoded["before"]["camera"]
            camera_config = self.config.cameras.get(camera)

            if camera_config is None or not camera_config.notifications.enabled:
                return
            if self.is_camera_suspended(camera):
                logger.debug(f"Notifications for {camera} are currently suspended.")
                return
            self.send_alert(decoded)
        if topic == "triggers":
            decoded = json.loads(payload)

            camera = decoded["camera"]
            name = decoded["name"]

            # ensure notifications are enabled and the specific trigger has
            # notification action enabled
            camera_config = self.config.cameras.get(camera)

            if (
                camera_config is None
                or not camera_config.notifications.enabled
                or name not in camera_config.semantic_search.triggers
                or "notification"
                not in camera_config.semantic_search.triggers[name].actions
            ):
                return

            if self.is_camera_suspended(camera):
                logger.debug(f"Notifications for {camera} are currently suspended.")
                return
            self.send_trigger(decoded)
        elif topic == "camera_monitoring":
            decoded = json.loads(payload)
            camera = decoded["camera"]
            camera_config = self.config.cameras.get(camera)

            if camera_config is None or not camera_config.notifications.enabled:
                return
            if self.is_camera_suspended(camera):
                logger.debug(f"Notifications for {camera} are currently suspended.")
                return
            self.send_camera_monitoring(decoded)
        elif topic == "notification_test":
            if not self.config.notifications.enabled and not any(
                cam.notifications.enabled for cam in self.config.cameras.values()
            ):
                logger.debug(
                    "No cameras have notifications enabled, test notification not sent"
                )
                return
            self.send_notification_test()

    def send_push_notification(
        self,
        user: str,
        payload: dict[str, Any],
        title: str,
        message: str,
        direct_url: str = "",
        image: str = "",
        notification_type: str = "alert",
        ttl: int = 0,
    ) -> None:
        notification = PushNotification(
            user=user,
            payload=payload,
            title=title,
            message=message,
            direct_url=direct_url,
            image=image,
            notification_type=notification_type,
            ttl=ttl,
        )
        self.notification_queue.put(notification)

    def _process_notifications(self) -> None:
        while not self.stop_event.is_set():
            try:
                notification = self.notification_queue.get(timeout=1.0)
                self.check_registrations()

                for pusher in self.web_pushers.get(notification.user, []):
                    self._push(pusher, notification)

            except queue.Empty:
                continue
            except Exception as e:
                logger.error(f"Error processing notification: {str(e)}")

    def _push(
        self, pusher: WebPusher, notification: PushNotification
    ) -> requests.Response:
        """Send a notification to one of the user's devices."""
        endpoint = pusher.subscription_info["endpoint"]

        headers = self.claim_headers[_vapid_audience(endpoint)].copy()
        headers["urgency"] = "high"

        resp = cast(
            requests.Response,
            pusher.send(
                headers=headers,
                ttl=notification.ttl,
                data=json.dumps(
                    {
                        "title": notification.title,
                        "message": notification.message,
                        "direct_url": notification.direct_url,
                        "image": notification.image,
                        "id": notification.payload.get("after", {}).get("id", ""),
                        "type": notification.notification_type,
                    }
                ),
                timeout=10,
            ),
        )

        if resp.status_code in GONE:
            with self.expired_subs_lock:
                self.expired_subs.setdefault(notification.user, []).append(endpoint)
            logger.debug(
                f"Notification endpoint expired for {notification.user}, received {resp.status_code}"
            )
        elif resp.status_code != 201:
            logger.warning(
                f"Failed to send notification to {notification.user} :: {resp.status_code}"
            )

        return resp

    def _refresh_user_cameras(self) -> None:
        """Rebuild the user-to-cameras access cache from the database."""
        all_camera_names = set(self.config.cameras.keys())
        roles_dict = self.config.auth.roles
        updated: dict[str, set[str]] = {}
        for user in User.select(User.username, User.role).dicts().iterator():
            allowed = User.get_allowed_cameras(
                user["role"], roles_dict, all_camera_names
            )
            updated[user["username"]] = set(allowed)
            logger.debug(
                "User %s has access to cameras: %s",
                user["username"],
                ", ".join(allowed),
            )
        self.user_cameras = updated

    def _user_has_camera_access(self, username: str, camera: str) -> bool:
        """Check if a user has access to a specific camera based on cached roles."""
        allowed = self.user_cameras.get(username)
        if allowed is None:
            logger.debug(f"No camera access information found for user {username}")
            return False
        return camera in allowed

    def _within_cooldown(self, camera: str) -> bool:
        now = time.monotonic()
        if now - self.last_notification_time < self.config.notifications.cooldown:
            logger.debug(
                f"Skipping notification for {camera} - in global cooldown period"
            )
            return True
        if (
            now - self.last_camera_notification_time[camera]
            < self.config.cameras[camera].notifications.cooldown
        ):
            logger.debug(
                f"Skipping notification for {camera} - in camera-specific cooldown period"
            )
            return True
        return False

    def send_notification_test(self) -> None:
        if not self.config.notifications.email:
            return

        self.check_registrations()

        logger.debug("Sending test notification")

        for user in self.web_pushers:
            self.send_push_notification(
                user=user,
                payload={},
                title="Test Notification",
                message="This is a test notification from Frigate.",
                direct_url="/",
                notification_type="test",
            )

    def send_alert(self, payload: dict[str, Any]) -> None:
        if (
            not self.config.notifications.email
            or payload["after"]["severity"] != "alert"
        ):
            return

        camera: str = payload["after"]["camera"]
        camera_name: str = getattr(
            self.config.cameras[camera], "friendly_name", None
        ) or titlecase(camera.replace("_", " "))
        current_time = time.monotonic()
        state = payload["type"]
        # what was only found later has an end from the beginning
        ended = state in ("end", "genai") or payload["after"].get("end_time")

        if state == "new" and ended:
            logger.debug(f"Skipping notification for {camera} - its end follows")
            return

        if self._within_cooldown(camera) and not self._has_new_alarm(payload["after"]):
            return

        if self.config.cameras[camera].notifications.only_unusual and self._is_usual(
            payload["after"]
        ):
            logger.debug(f"Skipping notification for {camera} - nothing is unusual")
            return

        self.check_registrations()

        unusual = payload["after"]["data"].get("unusual") or []

        # Don't notify if message is an update and important fields don't have an update
        if (
            state == "update"
            and payload["before"]["severity"] == payload["after"]["severity"]
            and len(payload["before"]["data"]["objects"])
            == len(payload["after"]["data"]["objects"])
            and len(payload["before"]["data"]["zones"])
            == len(payload["after"]["data"]["zones"])
            and len(payload["before"]["data"].get("unusual") or []) >= len(unusual)
            and not self._has_new_alarm(payload["after"])
        ):
            logger.debug(
                f"Skipping notification for {camera} - message is an update and important fields don't have an update"
            )
            return

        self.last_camera_notification_time[camera] = current_time
        self.last_notification_time = current_time

        reviewId = payload["after"]["id"]
        self.told_alarms[camera] = (reviewId, _get_alarms(payload["after"]))
        sorted_objects: set[str] = set()

        for obj in payload["after"]["data"]["objects"]:
            if "-verified" not in obj:
                sorted_objects.add(obj)

        sorted_objects.update(payload["after"]["data"]["sub_labels"])
        sorted_objects.update(map(get_name, payload["after"]["data"]["audio"]))

        image = f"{payload['after']['thumb_path'].replace(BASE_DIR, '')}"

        if state == "genai" and payload["after"]["data"]["metadata"]:
            base_title = payload["after"]["data"]["metadata"]["title"]
            threat_level = payload["after"]["data"]["metadata"].get(
                "potential_threat_level", 0
            )

            # Add prefix for threat levels 1 and 2
            if threat_level == 1:
                title = f"Needs Review: {base_title}"
            elif threat_level == 2:
                title = f"Security Concern: {base_title}"
            else:
                title = base_title

            if payload["after"]["data"]["metadata"].get("shortSummary"):
                message = payload["after"]["data"]["metadata"]["shortSummary"]
            else:
                message = f"Detected on {camera_name}"
        else:
            zone_names = payload["after"]["data"]["zones"]
            formatted_zone_names = []

            for zone_name in zone_names:
                if zone_name in self.config.cameras[camera].zones:
                    formatted_zone_names.append(
                        self.config.cameras[camera]
                        .zones[zone_name]
                        .get_formatted_name(zone_name)
                    )
                else:
                    formatted_zone_names.append(titlecase(zone_name.replace("_", " ")))

            object_names = titlecase(
                ", ".join(sorted(sorted_objects)).replace("_", " ")
            )
            title = f"{object_names}{' was' if ended else ''} detected"

            if formatted_zone_names:
                title += f" in {', '.join(formatted_zone_names)}"

            message = f"Detected on {camera_name}"

        if unusual:
            message = f"{message.rstrip('.')}. {tell(unusual[0])}"

        if ended:
            logger.debug(
                f"Sending a notification with state {state} and message {message}"
            )

        # if event is ongoing open to live view otherwise open to recordings view
        direct_url = f"/review?id={reviewId}" if ended else f"/#{camera}"
        ttl = 3600 if ended else NOTIFICATION_TTL_SECONDS[self.config.notifications.ttl]

        logger.debug(f"Sending push notification for {camera}, review ID {reviewId}")

        for user in self.web_pushers:
            if not self._user_has_camera_access(user, camera):
                logger.debug(
                    "Skipping notification for user %s - no access to camera %s",
                    user,
                    camera,
                )
                continue

            self.send_push_notification(
                user=user,
                payload=payload,
                title=title,
                message=message,
                direct_url=direct_url,
                image=image,
                ttl=ttl,
            )

        self.cleanup_registrations()

    def _has_new_alarm(self, review: dict[str, Any]) -> bool:
        """Whether there's a smoke alarm or the like that nobody was told about yet."""
        id, told = self.told_alarms.get(review["camera"], ("", frozenset()))
        alarms = _get_alarms(review)
        return bool(alarms - told if review["id"] == id else alarms)

    def _is_usual(self, review: dict[str, Any]) -> bool:
        """Whether it's known that there's nothing unusual about a review item."""
        data = review["data"]

        # Nothing is known about sounds
        if data.get("unusual") or data["audio"]:
            return False

        camera: str = review["camera"]
        tracked = self.config.cameras[camera].objects.track
        now = time.time()

        for name in data["objects"]:
            # with a logo it's called by that, no matter what has it
            kinds = [
                label
                for label, attributes in self.config.all_attributes_map.items()
                if name in attributes and label in tracked
            ] or [name.removesuffix("-verified")]

            if not all(self.habits.can_tell(camera, kind, now) for kind in kinds):
                return False

        return True

    def send_trigger(self, payload: dict[str, Any]) -> None:
        if not self.config.notifications.email:
            return

        camera: str = payload["camera"]
        camera_name: str = getattr(
            self.config.cameras[camera], "friendly_name", None
        ) or titlecase(camera.replace("_", " "))
        current_time = time.monotonic()

        if self._within_cooldown(camera):
            return

        self.check_registrations()

        self.last_camera_notification_time[camera] = current_time
        self.last_notification_time = current_time

        trigger_type = payload["type"]
        event_id = payload["event_id"]
        name = payload["name"]
        score = payload["score"]

        title = f"{name.replace('_', ' ')} triggered on {camera_name}"
        message = f"{titlecase(trigger_type)} trigger fired for {camera_name} with score {score:.2f}"
        image = f"api/events/{event_id}/thumbnail.webp"

        direct_url = f"/explore?event_id={event_id}"
        ttl = 0

        logger.debug(
            f"Sending push notification for {camera_name}, trigger name {name}"
        )

        for user in self.web_pushers:
            if not self._user_has_camera_access(user, camera):
                logger.debug(
                    "Skipping notification for user %s - no access to camera %s",
                    user,
                    camera,
                )
                continue

            self.send_push_notification(
                user=user,
                payload=payload,
                title=title,
                message=message,
                direct_url=direct_url,
                image=image,
                ttl=ttl,
            )

        self.cleanup_registrations()

    def send_camera_monitoring(self, payload: dict[str, Any]) -> None:
        camera: str = payload["camera"]
        camera_name: str = getattr(
            self.config.cameras[camera], "friendly_name", None
        ) or titlecase(camera.replace("_", " "))

        self.check_registrations()

        text: str = payload.get("message") or payload.get("reasoning", "")
        title = f"{camera_name}: Monitoring Alert"
        message = (text[:197] + "...") if len(text) > 200 else text

        logger.debug(f"Sending camera monitoring push notification for {camera_name}")

        for user in self.web_pushers:
            if not self._user_has_camera_access(user, camera):
                logger.debug(
                    "Skipping notification for user %s - no access to camera %s",
                    user,
                    camera,
                )
                continue

            self.send_push_notification(
                user=user,
                payload=payload,
                title=title,
                message=message,
            )

        self.cleanup_registrations()

    def send_message(self, message: Message) -> None:
        """Push a message from one of the user's rules, from an assistant or about a
        problem.

        This doesn't use the queue, so that it can be tried again later.

        Raises:
            NotSent: If nobody gets it
            Suspended: If nobody wants to get it right now
        """
        self._apply_config_updates()
        # somebody may have registered this moment, and tries it out now
        self.check_registrations(force=True)

        if (
            message.camera
            and self.is_camera_suspended(message.camera)
            # whoever tries it out is waiting for it
            and message.kind != "test"
        ):
            raise Suspended

        # a message can describe several cameras (a recap); only users who may
        # see every one of them receive it
        cameras = message.cameras or (
            [message.camera] if message.camera else self.config.cameras
        )
        # only a second look at an alert has a review behind it; the worker
        # offers "Mark as reviewed" for the alert type, so nothing else uses it
        review_id = message.facts.get("review_id")
        is_sent = False
        trouble = NotSent(Trouble.missing)

        for user, pushers in list(self.web_pushers.items()):
            if not all(self._user_has_camera_access(user, name) for name in cameras):
                continue

            notification = PushNotification(
                user=user,
                payload={
                    "after": {"id": review_id or f"{message.kind}-{message.time}"}
                },
                title=_shorten(message.title, 120),
                message=_shorten(message.text, 200),
                direct_url=message.page,
                image=message.picture_path,
                notification_type="alert" if review_id else "message",
                ttl=MESSAGE_TTL,
            )

            for pusher in pushers:
                try:
                    response = self._push(pusher, notification)
                except requests.RequestException:
                    trouble = NotSent(Trouble.unreachable, retry_after=0)
                except Exception as error:
                    logger.error(f"Unable to push a message: {type(error).__name__}")
                    trouble = NotSent(Trouble.broken, type(error).__name__)
                else:
                    if is_accepted(response):
                        is_sent = True
                    elif response.status_code not in GONE:
                        endpoint = pusher.subscription_info["endpoint"]
                        secrets = (endpoint, endpoint.rsplit("/", 1)[-1])
                        trouble = explain(response, secrets)

        self.cleanup_registrations()

        if not is_sent:
            raise trouble

    def stop(self) -> None:
        logger.info("Closing notification queue")
        if self.notification_thread is not None:
            self.notification_thread.join()
