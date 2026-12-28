"""Home Assistant MQTT discovery for the assistants.

Entities appear under one device next to the ones the Frigate integration
creates: an away-mode switch, a run-recap button, the last recap, a model
call counter, and one binary sensor per watch.
"""

import json
from typing import Any

from frigate.config.assistants import AssistantsConfig

DISCOVERY_PREFIX = "homeassistant"


def discovery_entities(
    prefix: str, cfg: AssistantsConfig
) -> dict[str, tuple[str, dict[str, Any]]]:
    """Return {object_id: (component, config payload)} for the current config."""
    node = f"{prefix}_assistants"
    device = {
        "identifiers": [node],
        "name": "Frigate assistants",
        "manufacturer": "Frigate",
        "model": "Assistants",
    }

    def base(object_id: str, name: str) -> dict[str, Any]:
        return {
            "name": name,
            "unique_id": f"{node}_{object_id}",
            "device": device,
        }

    entities: dict[str, tuple[str, dict[str, Any]]] = {
        "away_mode": (
            "switch",
            {
                **base("away_mode", "Away mode"),
                "command_topic": f"{prefix}/assistant_away/set",
                "state_topic": f"{prefix}/assistants/away/state",
                "payload_on": "ON",
                "payload_off": "OFF",
                "icon": "mdi:home-export-outline",
            },
        ),
        "run_recap": (
            "button",
            {
                **base("run_recap", "Send recap now"),
                "command_topic": f"{prefix}/assistant_recap/set",
                "payload_press": "RUN",
                "icon": "mdi:text-box-outline",
            },
        ),
        "last_recap": (
            "sensor",
            {
                **base("last_recap", "Last recap"),
                "state_topic": f"{prefix}/assistants/recap/state",
                "json_attributes_topic": f"{prefix}/assistants/recap/attributes",
                "icon": "mdi:text-box-check-outline",
            },
        ),
        "last_away_summary": (
            "sensor",
            {
                **base("last_away_summary", "Last away summary"),
                "state_topic": f"{prefix}/assistants/away_summary/state",
                "json_attributes_topic": f"{prefix}/assistants/away_summary/attributes",
                "icon": "mdi:home-import-outline",
            },
        ),
        "model_calls_today": (
            "sensor",
            {
                **base("model_calls_today", "AI model calls today"),
                "state_topic": f"{prefix}/assistants/status",
                "value_template": "{{ value_json.calls_today }}",
                "state_class": "total_increasing",
                "icon": "mdi:counter",
            },
        ),
    }

    for watch in cfg.watches:
        object_id = f"watch_{watch.name}"
        entities[object_id] = (
            "binary_sensor",
            {
                **base(object_id, watch.question.rstrip("?")),
                "state_topic": f"{prefix}/assistants/watch/{watch.name}/state",
                "json_attributes_topic": f"{prefix}/assistants/watch/{watch.name}/attributes",
                "payload_on": "ON",
                "payload_off": "OFF",
                "icon": "mdi:eye-check-outline",
            },
        )

    # Home Assistant doesn't want to hear of an "object_id" any more
    for object_id, (component, payload) in entities.items():
        payload["default_entity_id"] = f"{component}.{node}_{object_id}"

    return entities


def discovery_topic(prefix: str, component: str, object_id: str) -> str:
    return f"{DISCOVERY_PREFIX}/{component}/{prefix}_assistants/{object_id}/config"


def encode(payload: dict[str, Any]) -> str:
    return json.dumps(payload, separators=(",", ":"))
