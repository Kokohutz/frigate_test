"""Notification apis."""

import logging
import os
from typing import Any

from cryptography.hazmat.primitives import serialization
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from py_vapid import Vapid01, utils
from pydantic import BaseModel, Field

from frigate.api.auth import allow_any_authenticated
from frigate.api.defs.tags import Tags
from frigate.comms.webpush import MAX_ENDPOINT_LENGTH, validate_push_endpoint
from frigate.const import CONFIG_DIR
from frigate.models import User

logger = logging.getLogger(__name__)

router = APIRouter(tags=[Tags.notifications])


class DeviceBody(BaseModel):
    endpoint: str = Field(
        max_length=MAX_ENDPOINT_LENGTH,
        description="The address of the device's subscription",
    )


def _get_username(request: Request) -> str:
    """Get whose device it is. Without logins, that's always the admin."""
    if not request.app.frigate_config.auth.enabled:
        return "admin"

    # Read the authenticated user from the remote-user header set by the /auth endpoint.
    # This header is injected by Nginx after JWT validation and is always present for
    # requests that passed through allow_any_authenticated().
    username = request.headers.get("remote-user")
    return username if username and username != "anonymous" else "admin"


def _get_tokens(username: str) -> list[Any]:
    """Get the subscriptions of all devices of a user."""
    user = User.get_or_none(User.username == username)
    return (user.notification_tokens or []) if user else []


def _is_for(token: Any, endpoint: str) -> bool:
    return isinstance(token, dict) and token.get("endpoint") == endpoint


def _validate_subscription(sub: Any) -> str | None:
    """Return a reason the subscription is unusable, or None when it is valid."""
    if not isinstance(sub, dict):
        return "subscription must be an object"

    reason = validate_push_endpoint(sub.get("endpoint"))

    if reason:
        return reason

    keys = sub.get("keys")

    if not isinstance(keys, dict):
        return "subscription must include keys"

    # WebPusher raises on a missing key, which would break every send for the
    # user rather than just this registration
    for name in ("p256dh", "auth"):
        value = keys.get(name)

        if not isinstance(value, str) or not value:
            return f"subscription keys must include {name}"

    return None


@router.get(
    "/notifications/pubkey",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Get VAPID public key",
    description="""Gets the VAPID public key for the notifications.
    Returns the public key or an error if notifications are not enabled and there's no
    email address, which messages need.
    """,
)
def get_vapid_pub_key(request: Request):
    config = request.app.frigate_config
    notifications_enabled = config.notifications.enabled
    camera_notifications_enabled = [
        c for c in config.cameras.values() if c.enabled and c.notifications.enabled
    ]
    if not (
        notifications_enabled
        or camera_notifications_enabled
        or config.notifications.email
    ):
        return JSONResponse(
            content=({"success": False, "message": "Notifications are not enabled."}),
            status_code=400,
        )

    key = Vapid01.from_file(os.path.join(CONFIG_DIR, "notifications.pem"))
    raw_pub = key.public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return JSONResponse(content=utils.b64urlencode(raw_pub), status_code=200)


@router.post(
    "/notifications/register",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Register notifications",
    description="""Registers a notifications subscription.
    Returns a success message or an error if the subscription is not provided.
    """,
)
def register_notifications(request: Request, body: dict = None):
    username = _get_username(request)
    json: dict[str, Any] = body or {}
    sub = json.get("sub")

    if not sub:
        return JSONResponse(
            content={"success": False, "message": "Subscription must be provided."},
            status_code=400,
        )

    reason = _validate_subscription(sub)

    if reason:
        logger.warning(
            "Rejected notification registration for %s: %s", username, reason
        )
        return JSONResponse(
            content={"success": False, "message": f"Invalid subscription: {reason}"},
            status_code=400,
        )

    if any(_is_for(token, sub["endpoint"]) for token in _get_tokens(username)):
        # twice, it would get everything twice
        return JSONResponse(
            content={"success": True, "message": "Already registered."},
            status_code=200,
        )

    updated = (
        User.update(notification_tokens=User.notification_tokens.append(sub))
        .where(User.username == username)
        .execute()
    )

    if not updated:
        logger.warning(
            "Rejected notification registration for unknown user %s", username
        )
        return JSONResponse(
            content=({"success": False, "message": "Could not find user."}),
            status_code=404,
        )

    return JSONResponse(
        content=({"success": True, "message": "Successfully saved token."}),
        status_code=200,
    )


@router.post(
    "/notifications/registered",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Check a device",
    description="""Tells whether a device still gets the notifications of the logged-in
    user, which its browser can't know.
    """,
)
def check_device(request: Request, body: DeviceBody):
    tokens = _get_tokens(_get_username(request))
    return JSONResponse(
        content={"registered": any(_is_for(token, body.endpoint) for token in tokens)}
    )


@router.post(
    "/notifications/unregister",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Unregister notifications",
    description="""Removes a device of the logged-in user, so that it doesn't get any
    notifications.
    """,
)
def unregister_notifications(request: Request, body: DeviceBody):
    username = _get_username(request)
    tokens = _get_tokens(username)
    others = [token for token in tokens if not _is_for(token, body.endpoint)]

    if len(others) != len(tokens):
        User.update(notification_tokens=others).where(
            User.username == username
        ).execute()

    return JSONResponse(content={"success": True, "message": "Device removed."})
