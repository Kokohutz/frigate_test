"""
WebAuthn (FIDO2 / Passkey) registration and authentication endpoints.

Requires:  pip install webauthn>=2.0.0
Config:    auth.webauthn_rp_id (defaults to hostname)
           auth.webauthn_rp_name (defaults to "Argus NVR")

Flow:
  Register:  POST /auth/webauthn/register/begin  → options JSON
             POST /auth/webauthn/register/complete → stores credential
  Authenticate: POST /auth/webauthn/auth/begin   → options JSON
                POST /auth/webauthn/auth/complete → returns JWT (same as TOTP flow)
"""

import base64
import json
import logging
import re
import secrets
import time
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from pydantic import BaseModel

from frigate.api.auth import _validate_2fa_challenge, require_role

router = APIRouter(prefix="/auth/webauthn", tags=["webauthn"])
logger = logging.getLogger(__name__)

# In-memory challenge store (per session — replace with Redis for multi-process).
# Bounded to avoid unbounded growth from an attacker flooding /auth/begin with
# unique usernames; oldest pending challenges are evicted first.
_MAX_PENDING_CHALLENGES = 1024
_pending_challenges: dict[str, bytes] = {}


def _store_challenge(key: str, challenge: bytes) -> None:
    """Store a pending challenge, evicting the oldest if the store is full."""
    if len(_pending_challenges) >= _MAX_PENDING_CHALLENGES:
        # dict preserves insertion order; drop the oldest entry
        oldest = next(iter(_pending_challenges))
        _pending_challenges.pop(oldest, None)
    _pending_challenges[key] = challenge


def _credential_id_to_hex(raw_id: str) -> str:
    """Decode a base64url WebAuthn credential id to the hex form we store."""
    padded = raw_id + "=" * (-len(raw_id) % 4)
    return base64.urlsafe_b64decode(padded).hex()


def _expected_origin(request: Request) -> str:
    """Origin the browser reports in clientDataJSON.

    It includes the port (e.g. https://host:8971), which request.url.hostname
    drops, so prefer the X-Forwarded-* headers nginx sets from the client's
    own request.
    """
    proto = request.headers.get("x-forwarded-proto") or "https"
    host = request.headers.get("x-forwarded-host") or request.headers.get("host")
    if not host:
        host = request.url.hostname or ""
    return f"{proto}://{host}"


def _rp_id(request: Request) -> str:
    return (
        getattr(request.app.frigate_config.auth, "webauthn_rp_id", None)
        or request.url.hostname
    )


def _device_label(user_agent: str) -> str:
    """Short, readable passkey name from a User-Agent, e.g. "Chrome on macOS"."""
    ua = user_agent or ""
    browser = next(
        (
            name
            for token, name in (
                ("Edg/", "Edge"),
                ("OPR/", "Opera"),
                ("Firefox/", "Firefox"),
                ("Chrome/", "Chrome"),
                ("Safari/", "Safari"),
            )
            if token in ua
        ),
        "Browser",
    )
    system = next(
        (
            name
            for token, name in (
                ("iPhone", "iPhone"),
                ("iPad", "iPad"),
                ("Android", "Android"),
                ("Windows", "Windows"),
                ("Mac OS X", "macOS"),
                ("CrOS", "ChromeOS"),
                ("Linux", "Linux"),
            )
            if token in ua
        ),
        None,
    )
    return f"{browser} on {system}" if system else browser


# Passkeys registered before device labels were named after the raw
# User-Agent, cut to 30 characters: "Passkey (Mozilla/5.0 (X11; Linux x86_64) Ap)".
_LEGACY_UA_NAME = re.compile(r"^Passkey \((Mozilla/.*)\)$")


def _display_name(name: str) -> str:
    """Readable name for a stored passkey, upgrading legacy UA-based names."""
    match = _LEGACY_UA_NAME.match(name or "")
    return _device_label(match.group(1)) if match else name


def _authenticated_user(request: Request) -> str | None:
    """Return the trusted username set by the /auth endpoint (never the body)."""
    user = request.headers.get("remote-user")
    if not user or user == "anonymous":
        return None
    return user


class WebAuthnAuthBeginBody(BaseModel):
    username: str
    challenge_token: str  # the 2FA challenge token from /login


class WebAuthnAuthCompleteBody(BaseModel):
    username: str
    credential: dict
    challenge_token: str  # the 2FA challenge token from /login


@router.post("/register/begin", dependencies=[Depends(require_role(["admin"]))])
async def register_begin(request: Request):
    """Begin WebAuthn credential registration. Returns PublicKeyCredentialCreationOptions.

    The credential is always enrolled for the authenticated user (from the
    trusted remote-user header), never a username supplied in the request body.
    """
    try:
        import webauthn
        from webauthn.helpers.structs import (
            AuthenticatorSelectionCriteria,
            PublicKeyCredentialDescriptor,
            UserVerificationRequirement,
        )
    except ImportError:
        raise HTTPException(
            status_code=501,
            detail="webauthn package not installed. Run: pip install webauthn>=2.0.0",
        ) from None

    username = _authenticated_user(request)
    if not username:
        raise HTTPException(status_code=401, detail="Authentication required")

    rp_id = _rp_id(request)
    rp_name = (
        getattr(request.app.frigate_config.auth, "webauthn_rp_name", None)
        or "Argus NVR"
    )

    from frigate.models import WebAuthnCredential

    # Tell the browser which authenticators are already enrolled so the same
    # one cannot be registered twice.
    existing = [
        PublicKeyCredentialDescriptor(id=bytes.fromhex(c.credential_id))
        for c in WebAuthnCredential.select().where(
            WebAuthnCredential.username == username
        )
    ]

    options = webauthn.generate_registration_options(
        rp_id=rp_id,
        rp_name=rp_name,
        user_name=username,
        user_display_name=username,
        exclude_credentials=existing,
        authenticator_selection=AuthenticatorSelectionCriteria(
            user_verification=UserVerificationRequirement.PREFERRED,
        ),
    )
    _store_challenge(f"reg:{username}", options.challenge)
    return json.loads(webauthn.options_to_json(options))


@router.post("/register/complete", dependencies=[Depends(require_role(["admin"]))])
async def register_complete(request: Request, body: dict[str, Any] = Body(...)):
    """Complete registration and persist the WebAuthn credential.

    Accepts either the raw browser registration response (what the web UI
    posts) or ``{"credential": {...}}``. Any username in the body is ignored:
    the credential is always bound to the trusted remote-user.
    """
    try:
        import webauthn
    except ImportError:
        raise HTTPException(
            status_code=501, detail="webauthn package not installed"
        ) from None

    username = _authenticated_user(request)
    if not username:
        raise HTTPException(status_code=401, detail="Authentication required")

    credential = body.get("credential", body)
    if not isinstance(credential, dict):
        raise HTTPException(status_code=400, detail="Invalid credential")

    challenge = _pending_challenges.pop(f"reg:{username}", None)
    if not challenge:
        raise HTTPException(status_code=400, detail="No pending registration challenge")

    rp_id = _rp_id(request)
    expected_origin = _expected_origin(request)

    try:
        verification = webauthn.verify_registration_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=rp_id,
            expected_origin=expected_origin,
        )
    except Exception as e:
        raise HTTPException(
            status_code=400, detail=f"Registration verification failed: {e}"
        ) from e

    # Store credential in DB for the authenticated user
    from frigate.models import WebAuthnCredential

    WebAuthnCredential.create(
        username=username,
        credential_id=verification.credential_id.hex(),
        public_key=verification.credential_public_key.hex(),
        sign_count=verification.sign_count,
        name=_passkey_name(body, request),
        created_at=time.time(),
    )
    return {"status": "ok"}


def _passkey_name(body: dict, request: Request) -> str:
    """Use the name the user typed, else describe the device it came from."""
    name = body.get("name")
    if isinstance(name, str) and name.strip():
        return name.strip()[:100]
    return _device_label(request.headers.get("User-Agent", ""))


@router.post("/auth/begin")
async def auth_begin(body: WebAuthnAuthBeginBody, request: Request):
    """Begin WebAuthn authentication. Returns PublicKeyCredentialRequestOptions."""
    try:
        import webauthn
        from webauthn.helpers.structs import (
            PublicKeyCredentialDescriptor,
            UserVerificationRequirement,
        )
    except ImportError:
        raise HTTPException(
            status_code=501, detail="webauthn package not installed"
        ) from None

    # Passkeys are a second factor: require the password-verified challenge
    # from /login first. Without this, this unauthenticated endpoint leaks
    # which usernames exist / have passkeys, and lets anyone overwrite or
    # evict another user's pending challenge.
    _validate_2fa_challenge(body.challenge_token, body.username, request)

    from frigate.models import WebAuthnCredential

    creds = list(
        WebAuthnCredential.select().where(WebAuthnCredential.username == body.username)
    )
    if not creds:
        raise HTTPException(
            status_code=404,
            detail="No WebAuthn credentials registered for this user",
        )

    rp_id = _rp_id(request)
    allow_credentials = [
        PublicKeyCredentialDescriptor(id=bytes.fromhex(c.credential_id)) for c in creds
    ]

    options = webauthn.generate_authentication_options(
        rp_id=rp_id,
        allow_credentials=allow_credentials,
        user_verification=UserVerificationRequirement.PREFERRED,
    )
    _store_challenge(f"auth:{body.username}", options.challenge)
    return json.loads(webauthn.options_to_json(options))


@router.post("/auth/complete")
async def auth_complete(body: WebAuthnAuthCompleteBody, request: Request):
    """Complete WebAuthn authentication and exchange for a session JWT."""
    try:
        import webauthn
    except ImportError:
        raise HTTPException(
            status_code=501, detail="webauthn package not installed"
        ) from None

    # Check the password-verified challenge before consuming the pending
    # WebAuthn challenge, so an unauthenticated caller cannot burn it.
    _validate_2fa_challenge(body.challenge_token, body.username, request)

    challenge = _pending_challenges.pop(f"auth:{body.username}", None)
    if not challenge:
        raise HTTPException(
            status_code=400, detail="No pending authentication challenge"
        )

    from frigate.models import WebAuthnCredential

    # Decode the client-supplied base64url credential id to the hex form we
    # store, then match byte-for-byte (constant-time). A substring match would
    # let a crafted id collide with the wrong stored credential.
    try:
        cred_id_hex = _credential_id_to_hex(body.credential.get("id", ""))
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid credential id") from None

    creds = list(
        WebAuthnCredential.select().where(WebAuthnCredential.username == body.username)
    )
    matching = next(
        (c for c in creds if secrets.compare_digest(c.credential_id, cred_id_hex)),
        None,
    )
    if not matching:
        raise HTTPException(status_code=400, detail="Unknown credential")

    rp_id = _rp_id(request)
    expected_origin = _expected_origin(request)

    try:
        verification = webauthn.verify_authentication_response(
            credential=body.credential,
            expected_challenge=challenge,
            expected_rp_id=rp_id,
            expected_origin=expected_origin,
            credential_public_key=bytes.fromhex(matching.public_key),
            credential_current_sign_count=matching.sign_count,
        )
    except Exception as e:
        raise HTTPException(
            status_code=400, detail=f"Authentication failed: {e}"
        ) from e

    # Update sign count and when it was last used
    WebAuthnCredential.update(
        sign_count=verification.new_sign_count, last_used=time.time()
    ).where(WebAuthnCredential.id == matching.id).execute()

    # Exchange the challenge_token (from /login step 1) for a final session JWT
    # Reuse the 2FA token exchange logic from auth.py
    from frigate.api.auth import _exchange_2fa_challenge_for_session

    return await _exchange_2fa_challenge_for_session(
        body.username, body.challenge_token, request
    )


def _credential_to_dict(cred: Any) -> dict[str, Any]:
    created = None
    if cred.created_at:
        created = datetime.fromtimestamp(cred.created_at, tz=UTC).isoformat()
    last_used = None
    if getattr(cred, "last_used", None):
        last_used = datetime.fromtimestamp(cred.last_used, tz=UTC).isoformat()
    return {
        "id": cred.id,
        "name": _display_name(cred.name),
        "created_at": created,
        "last_used": last_used,
        "credential_id_prefix": cred.credential_id[:16] + "...",
    }


@router.get("/credentials", dependencies=[Depends(require_role(["admin"]))])
async def list_own_credentials(request: Request):
    """List the authenticated user's own WebAuthn credentials."""
    from frigate.models import WebAuthnCredential

    username = _authenticated_user(request)
    if not username:
        raise HTTPException(status_code=401, detail="Authentication required")

    creds = WebAuthnCredential.select().where(WebAuthnCredential.username == username)
    return [_credential_to_dict(c) for c in creds]


@router.get("/credentials/{username}", dependencies=[Depends(require_role(["admin"]))])
async def list_credentials(username: str, request: Request):
    """List registered WebAuthn credentials for a user (admin only)."""
    from frigate.models import WebAuthnCredential

    creds = list(
        WebAuthnCredential.select().where(WebAuthnCredential.username == username)
    )
    return [_credential_to_dict(c) for c in creds]


@router.delete(
    "/credentials/{credential_id}", dependencies=[Depends(require_role(["admin"]))]
)
async def delete_credential(credential_id: int, request: Request):
    """Delete a WebAuthn credential.

    Admins may delete any credential; non-admins (should not reach here given the
    admin dependency, but enforced defensively) may only delete their own.
    """
    from frigate.models import WebAuthnCredential

    try:
        cred = WebAuthnCredential.get_by_id(credential_id)
    except Exception:
        raise HTTPException(status_code=404, detail="Credential not found") from None

    requester = _authenticated_user(request)
    role = request.headers.get("remote-role")
    if role != "admin" and cred.username != requester:
        raise HTTPException(status_code=403, detail="Not permitted")

    cred.delete_instance()
    return {"status": "ok"}
