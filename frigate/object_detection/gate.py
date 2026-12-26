"""Keeps pictures from a detector on the internet while local mode is on."""

import logging

from frigate.comms.config_updater import ConfigSubscriber
from frigate.util.network import Place, find_place

logger = logging.getLogger(__name__)


def may_get_pictures(address: str, local_mode: bool) -> bool:
    """Tell whether a detector on another computer may get pictures.

    Args:
        address: Where it runs
        local_mode: Whether nothing may be sent to the internet
    """
    return not local_mode or find_place(address) == Place.home


class PictureGate:
    """Tells whether the detector of this process may get pictures right now."""

    def __init__(self, address: str | None, local_mode: bool) -> None:
        """Start to listen to whether local mode is on.

        Args:
            address: Where the detector runs, if that's another computer
            local_mode: Whether it's on now
        """
        self.address = address
        self.local_mode = local_mode
        self.updates = ConfigSubscriber("config/local_mode") if address else None
        self._was_open = True

    def is_open(self) -> bool:
        if self.address is None or self.updates is None:
            return True

        while (update := self.updates.check_for_update())[0] is not None:
            self.local_mode = bool(update[1])

        is_open = may_get_pictures(self.address, self.local_mode)

        if self._was_open and not is_open:
            logger.warning(
                "Local mode is on, and the detector at %s isn't in the own network, so it gets no pictures",
                self.address,
            )

        self._was_open = is_open
        return is_open

    def stop(self) -> None:
        if self.updates is not None:
            self.updates.stop()
