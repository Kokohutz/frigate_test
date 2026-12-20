"""Site-to-site VPN (WireGuard) support for reaching cameras on remote networks."""

import os
from typing import Optional

from frigate.vpn.manager import VpnError, VpnManager

_manager: Optional[VpnManager] = None


def get_vpn_manager() -> VpnManager:
    global _manager
    if _manager is None:
        if os.geteuid() == 0:
            _manager = VpnManager()
        else:
            # Unprivileged (the default): runtime operations go through the
            # root vpn-helper service.
            from frigate.vpn.helper import HelperClient

            _manager = VpnManager(remote=HelperClient())
    return _manager


__all__ = ["VpnError", "VpnManager", "get_vpn_manager"]
