"""Model Context Protocol endpoint for AI agents.

Exposes the same tools the built-in chat uses (search detections, live
context, recaps, exports, camera state, ...) over MCP's Streamable HTTP
transport at ``/api/mcp``, so agents built with the Claude Agent SDK, Claude
Code or any other MCP client can work with Frigate.

The endpoint is stateless and answers every request with a single JSON
response (no SSE stream), which the Streamable HTTP transport allows. It sits
behind the normal /auth check on the authenticated port, so callers are a
Frigate user: their role decides which cameras they see, and only admins get
the tools that change something. Agents sign in with an agent token: a JWT
limited to this endpoint (see ``MCP_TOKEN_SCOPE`` and ``auth.auth``).
"""

from __future__ import annotations

import datetime
import json
import logging
import secrets
import time
from typing import Any

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse, Response
from joserfc import jwt
from pydantic import BaseModel, Field

from frigate.api.auth import (
    MCP_TOKEN_SCOPE,
    _audit,
    allow_any_authenticated,
    get_allowed_cameras_for_filter,
    require_role,
)
from frigate.api.chat import (
    _embeddings_language,
    _execute_tool_internal,
    _get_live_frame_image_url,
    _request_roles,
)
from frigate.api.defs.tags import Tags
from frigate.genai.prompts import (
    build_chat_system_prompt,
    get_attribute_classifications,
    get_tool_definitions,
)
from frigate.models import User
from frigate.version import VERSION

logger = logging.getLogger(__name__)

router = APIRouter(tags=[Tags.chat])

# Handshake-era revisions of the protocol. Clients that probe with the newer
# stateless ``server/discover`` get "method not found" and fall back to
# ``initialize``, which every current client supports.
SUPPORTED_PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
LATEST_PROTOCOL_VERSION = SUPPORTED_PROTOCOL_VERSIONS[-1]

# JSON-RPC error codes
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

MAX_BATCH = 20

# Tools only the MCP endpoint offers. The chat gets the same facts from its
# system prompt, which an MCP client does not have.
_CONTEXT_TOOL = {
    "type": "function",
    "access": "read",
    "function": {
        "name": "get_frigate_context",
        "description": (
            "Current server date, time and timezone, the cameras (with IDs, "
            "friendly names, zones and whether detection and recording are on) "
            "and guidance on choosing search filters. Call this first."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

_TOOL_TITLES = {
    "get_frigate_context": "Frigate context",
    "search_objects": "Search detections",
    "get_categorized_object_names": "Known names",
    "find_similar_objects": "Find similar objects",
    "set_camera_state": "Change camera setting",
    "get_live_context": "Live camera view",
    "start_camera_watch": "Start camera watch",
    "stop_camera_watch": "Stop camera watch",
    "get_profile_status": "Profile status",
    "get_recap": "Activity recap",
    "get_export_cases": "Export cases",
    "create_export": "Export clip",
    "get_event_image": "Event image",
}


def create_agent_token(
    username: str, role: str, days: int, secret: Any
) -> tuple[str, int]:
    """Sign an agent token: a JWT that /auth accepts only for /api/mcp."""
    now = int(time.time())
    expiration = now + days * 86400
    token = jwt.encode(
        {"alg": "HS256"},
        {
            "sub": username,
            "role": role,
            "iat": now,
            "exp": expiration,
            "scope": MCP_TOKEN_SCOPE,
            "jti": secrets.token_hex(8),
        },
        secret,
    )
    return token, expiration


def _rpc_result(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _rpc_error(
    request_id: Any, code: int, message: str, data: Any = None
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def _is_admin(request: Request) -> bool:
    return "admin" in _request_roles(request)


def _chat_tools(request: Request) -> list[dict[str, Any]]:
    """Frigate's chat tools plus the MCP context tool, filtered by role."""
    config = request.app.frigate_config
    tools = [_CONTEXT_TOOL] + get_tool_definitions(
        semantic_search_enabled=bool(getattr(config.semantic_search, "enabled", False)),
        attribute_classifications=get_attribute_classifications(config),
        embeddings_language=_embeddings_language(config),
    )
    if not _is_admin(request):
        tools = [t for t in tools if t.get("access") != "write"]
    return tools


def _to_mcp_tool(tool: dict[str, Any]) -> dict[str, Any]:
    function = tool["function"]
    name = function["name"]
    schema = dict(function.get("parameters") or {"type": "object"})
    schema.setdefault("type", "object")
    schema.setdefault("properties", {})
    required = function.get("required")
    if required and not schema.get("required"):
        schema["required"] = required
    if not schema.get("required"):
        schema.pop("required", None)
    read_only = tool.get("access") != "write"
    return {
        "name": name,
        "title": _TOOL_TITLES.get(name, name.replace("_", " ").capitalize()),
        "description": function.get("description", ""),
        "inputSchema": schema,
        "annotations": {
            "readOnlyHint": read_only,
            "destructiveHint": False,
            "idempotentHint": read_only,
            "openWorldHint": False,
        },
    }


def _frigate_context(request: Request, allowed_cameras: list[str]) -> dict[str, Any]:
    config = request.app.frigate_config
    now = datetime.datetime.now().astimezone()
    cameras = []
    for name in allowed_cameras:
        camera = config.cameras.get(name)
        if camera is None:
            continue
        cameras.append(
            {
                "id": name,
                "friendly_name": camera.friendly_name or name.replace("_", " ").title(),
                "enabled": camera.enabled,
                "detect": camera.detect.enabled,
                "record": camera.record.enabled,
                "zones": [
                    {"id": zone, "name": zone_config.get_formatted_name(zone)}
                    for zone, zone_config in camera.zones.items()
                ],
            }
        )
    semantic = bool(getattr(config.semantic_search, "enabled", False))
    return {
        "server_time_local": now.isoformat(timespec="seconds"),
        "timezone": now.tzname(),
        "cameras": cameras,
        "semantic_search_enabled": semantic,
        "can_change_settings": _is_admin(request),
        "guidance": build_chat_system_prompt(
            config=config,
            allowed_cameras=allowed_cameras,
            semantic_search_enabled=semantic,
            attribute_classifications=get_attribute_classifications(config),
        ),
    }


def _tool_content(result: Any) -> tuple[list[dict[str, Any]], bool]:
    """Turn a chat tool result into MCP content blocks."""
    content: list[dict[str, Any]] = []
    image_block: dict[str, Any] | None = None
    if isinstance(result, dict):
        result = dict(result)
        image_url = result.pop("_image_url", None)
        image_text = result.pop("_image_text", None)
        if isinstance(image_url, str) and image_url.startswith("data:"):
            header, _, data = image_url.partition(",")
            mime = header[5:].split(";", 1)[0] or "image/jpeg"
            image_block = {"type": "image", "data": data, "mimeType": mime}
            if image_text:
                result.setdefault("image", image_text)
    is_error = isinstance(result, dict) and (
        "error" in result or result.get("success") is False
    )
    content.append(
        {"type": "text", "text": json.dumps(result, default=str, ensure_ascii=False)}
    )
    if image_block is not None:
        content.append(image_block)
    return content, is_error


async def _call_tool(
    request: Request, params: dict[str, Any], allowed_cameras: list[str]
) -> dict[str, Any] | tuple[int, str]:
    name = params.get("name")
    arguments = params.get("arguments") or {}
    if not isinstance(name, str) or not isinstance(arguments, dict):
        return (INVALID_PARAMS, "tools/call needs a tool name and an arguments object")

    tools = {t["function"]["name"]: t for t in _chat_tools(request)}
    if name not in tools:
        return (INVALID_PARAMS, f"Unknown tool: {name}")

    if name == "get_frigate_context":
        result: Any = _frigate_context(request, allowed_cameras)
    else:
        try:
            result = await _execute_tool_internal(
                name, arguments, request, allowed_cameras
            )
            # The chat attaches the live frame only when its own model reads
            # images; MCP clients are agents that do, so always attach it.
            if (
                name == "get_live_context"
                and isinstance(result, dict)
                and "error" not in result
                and "_image_url" not in result
            ):
                image_url = await _get_live_frame_image_url(
                    request, str(arguments.get("camera")), allowed_cameras
                )
                if image_url:
                    result["_image_url"] = image_url
                    result["_image_text"] = f"Live frame from {result['camera']}."
        except Exception:
            logger.exception("MCP tool %s failed", name)
            result = {"error": f"{name} failed; see the Frigate logs for details."}

    content, is_error = _tool_content(result)
    return {"content": content, "isError": is_error}


async def _handle_message(
    request: Request, message: Any, allowed_cameras: list[str]
) -> dict[str, Any] | None:
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _rpc_error(None, INVALID_REQUEST, "Not a JSON-RPC 2.0 message")

    method = message.get("method")
    request_id = message.get("id")
    is_notification = "id" not in message

    if not isinstance(method, str):
        # Responses from the client need no reply (this server never sends
        # requests); anything else without a method is malformed.
        if is_notification or "result" in message or "error" in message:
            return None
        return _rpc_error(request_id, INVALID_REQUEST, "Missing method")

    if is_notification:
        return None

    params = message.get("params") or {}
    if not isinstance(params, dict):
        return _rpc_error(request_id, INVALID_PARAMS, "params must be an object")

    if method == "initialize":
        requested = params.get("protocolVersion")
        version = (
            requested
            if requested in SUPPORTED_PROTOCOL_VERSIONS
            else LATEST_PROTOCOL_VERSION
        )
        return _rpc_result(
            request_id,
            {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {
                    "name": "frigate",
                    "title": "Frigate NVR",
                    "version": VERSION,
                },
                "instructions": (
                    "Tools for a Frigate security camera NVR. Call "
                    "get_frigate_context first for the current server time, "
                    "the camera and zone IDs to pass to other tools, and how "
                    "to choose search filters. Quote the *_local times from "
                    "results instead of converting timestamps yourself."
                ),
            },
        )

    if method == "ping":
        return _rpc_result(request_id, {})

    if method == "tools/list":
        return _rpc_result(
            request_id,
            {"tools": [_to_mcp_tool(t) for t in _chat_tools(request)]},
        )

    if method == "tools/call":
        outcome = await _call_tool(request, params, allowed_cameras)
        if isinstance(outcome, tuple):
            return _rpc_error(request_id, outcome[0], outcome[1])
        return _rpc_result(request_id, outcome)

    return _rpc_error(request_id, METHOD_NOT_FOUND, f"Method not found: {method}")


def _disabled_response() -> JSONResponse:
    return JSONResponse(
        content=_rpc_error(
            None,
            INVALID_REQUEST,
            "The MCP server is turned off. An admin can turn it on in "
            "Settings > AI agents (MCP).",
        ),
        status_code=403,
    )


@router.post(
    "/mcp",
    dependencies=[Depends(allow_any_authenticated())],
    summary="MCP endpoint",
    description="Model Context Protocol (Streamable HTTP, JSON responses) for AI agents.",
)
async def mcp_endpoint(
    request: Request,
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
) -> Response:
    if not request.app.frigate_config.mcp.enabled:
        return _disabled_response()

    try:
        payload = json.loads(await request.body())
    except (ValueError, UnicodeDecodeError):
        return JSONResponse(
            content=_rpc_error(None, PARSE_ERROR, "Invalid JSON"), status_code=400
        )

    if isinstance(payload, list):
        if not payload or len(payload) > MAX_BATCH:
            return JSONResponse(
                content=_rpc_error(None, INVALID_REQUEST, "Bad batch size"),
                status_code=400,
            )
        replies = [
            reply
            for message in payload
            if (reply := await _handle_message(request, message, allowed_cameras))
            is not None
        ]
        if not replies:
            return Response(status_code=202)
        return JSONResponse(content=replies)

    reply = await _handle_message(request, payload, allowed_cameras)
    if reply is None:
        return Response(status_code=202)
    return JSONResponse(content=reply)


@router.get(
    "/mcp",
    dependencies=[Depends(allow_any_authenticated())],
    summary="MCP server-sent events stream (not offered)",
)
def mcp_stream() -> Response:
    # This server never pushes messages, so it does not open an SSE stream.
    return Response(status_code=405, headers={"Allow": "POST"})


@router.delete(
    "/mcp",
    dependencies=[Depends(allow_any_authenticated())],
    summary="End an MCP session (stateless; nothing to end)",
)
def mcp_end_session() -> Response:
    return Response(status_code=405, headers={"Allow": "POST"})


class AgentTokenBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    days: int = Field(ge=1, le=365)


@router.post(
    "/mcp/token",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Create an MCP agent token",
    description=(
        "Signs a token that lets an AI agent use /api/mcp as the given user. "
        "The token is accepted only by the MCP endpoint. It stops working when "
        "it expires, when the user's password changes, when the user is "
        "deleted, or when the MCP server is turned off."
    ),
)
def create_mcp_token(request: Request, body: AgentTokenBody = Body(...)):
    config = request.app.frigate_config
    if not config.mcp.enabled:
        return JSONResponse(
            content={"success": False, "message": "Turn on the MCP server first."},
            status_code=400,
        )
    if body.days > config.mcp.max_token_days:
        return JSONResponse(
            content={
                "success": False,
                "message": f"Tokens can last at most {config.mcp.max_token_days} days.",
            },
            status_code=400,
        )
    user = User.get_or_none(User.username == body.username)
    if user is None:
        return JSONResponse(
            content={"success": False, "message": "No such user."}, status_code=404
        )

    token, expiration = create_agent_token(
        user.username, user.role, body.days, request.app.jwt_token
    )
    expires = datetime.datetime.fromtimestamp(expiration).isoformat(timespec="minutes")
    logger.info(
        "MCP agent token created for user %s (expires %s)", user.username, expires
    )
    _audit(
        request,
        request.headers.get("remote-user", "unknown"),
        "mcp_token_created",
        json.dumps({"for_user": user.username, "expires": expires}),
    )
    return JSONResponse(
        content={
            "success": True,
            "token": token,
            "username": user.username,
            "role": user.role,
            "expires_at": expiration,
        }
    )
