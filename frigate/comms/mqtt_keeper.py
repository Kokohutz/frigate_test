"""Changes the MQTT broker while Frigate is running."""

import logging
import threading
from collections.abc import Callable
from typing import Any

from frigate.comms.dispatcher import Dispatcher
from frigate.comms.mqtt import MqttClient
from frigate.config import FrigateConfig

logger = logging.getLogger(__name__)


class MqttKeeper:
    """Connects to the broker that's in the settings, whenever that has changed."""

    def __init__(
        self,
        config: FrigateConfig,
        get_config: Callable[[], FrigateConfig],
        dispatcher: Dispatcher,
        say_goodbye: Callable[[], None],
    ) -> None:
        """Get ready.

        Args:
            config: The settings that the current connection was made with
            get_config: Gets the current settings
            dispatcher: Has the connection
            say_goodbye: Is called while the old one is still there, if it won't be
                used any more
        """
        self.get_config = get_config
        self.dispatcher = dispatcher
        self.say_goodbye = say_goodbye
        self.used = _describe(config)
        self._lock = threading.Lock()

    def wake(self) -> None:
        """Look at the settings again. Nobody has to wait for that."""
        if _describe(self.get_config()) != self.used:
            threading.Thread(
                target=self.update, name="mqtt_keeper", daemon=True
            ).start()

    def update(self) -> None:
        """Use the current settings."""
        with self._lock:
            config = self.get_config()
            wanted = _describe(config)

            if wanted == self.used:
                return

            if (
                not config.mqtt.enabled
                or any(wanted[key] != self.used[key] for key in ("host", "port"))
            ) and self.dispatcher.get_mqtt_session() is not None:
                self.say_goodbye()

            self.used = wanted
            logger.info("The MQTT settings have changed, so there's a new connection")
            self.dispatcher.replace_mqtt(
                MqttClient(config) if config.mqtt.enabled else None
            )


def _describe(config: FrigateConfig) -> dict[str, Any]:
    settings = config.mqtt.model_dump(exclude={"stats_interval"})
    return settings | {"hello": config.home_assistant.discovery_prefix}
