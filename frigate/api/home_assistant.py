"""Home Assistant: finding it, connecting to its broker, and how that's going."""

from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from frigate.api.auth import require_role
from frigate.api.defs.tags import Tags
from frigate.config import FrigateConfig, MqttConfig
from frigate.const import REDACTED_CREDENTIAL_SENTINEL
from frigate.home_assistant import get_bridge
from frigate.home_assistant.bridge import HomeAssistantBridge
from frigate.home_assistant.entities import describe_places
from frigate.home_assistant.finder import find, test_broker

router = APIRouter(
    tags=[Tags.home_assistant], dependencies=[Depends(require_role(["admin"]))]
)

NO_STORE = {"Cache-Control": "no-store"}


class BrokerBody(BaseModel):
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(default=1883, ge=1, le=65535)
    user: str | None = Field(default=None, max_length=500)
    password: str | None = Field(default=None, max_length=500)


def the_bridge() -> HomeAssistantBridge:
    bridge = get_bridge()

    if bridge is None:
        raise HTTPException(status_code=503, detail="Frigate is still starting")

    return bridge


@router.get("/home_assistant")
def get_status(
    request: Request, bridge: HomeAssistantBridge = Depends(the_bridge)
) -> JSONResponse:
    """Get whether the broker can be reached, and what's in Home Assistant."""
    config: FrigateConfig = request.app.frigate_config
    return JSONResponse(
        content={
            "broker": request.app.dispatcher.describe_mqtt(),
            **bridge.describe(),
            "places": describe_places(config),
        },
        headers=NO_STORE,
    )


@router.post("/home_assistant/find")
def find_home_assistant(request: Request) -> JSONResponse:
    """Look for Home Assistant and MQTT brokers in the own network.

    This knocks at two ports of each device in the networks of the cameras, of the
    viewer and of Frigate itself.
    """
    config: FrigateConfig = request.app.frigate_config
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    viewer = forwarded or (request.client.host if request.client else None)
    found = find(config, [viewer, request.url.hostname])
    return JSONResponse(content=asdict(found), headers=NO_STORE)


@router.post("/home_assistant/test")
def test_connection(request: Request, body: BrokerBody) -> JSONResponse:
    """Find out whether Frigate can use an MQTT broker. This doesn't save anything."""
    config: FrigateConfig = request.app.frigate_config
    values = body.model_dump()

    if values["password"] == REDACTED_CREDENTIAL_SENTINEL:
        values["password"] = config.mqtt.password

    # the certificates stay as they are
    kept = config.mqtt.model_dump(
        include={"tls_ca_certs", "tls_client_cert", "tls_client_key", "tls_insecure"}
    )

    try:
        settings = MqttConfig.model_validate(kept | values)
    except ValidationError:
        # the values are secret
        raise HTTPException(status_code=422, detail="Not valid") from None

    return JSONResponse(content={"result": test_broker(settings, config.local_mode)})
