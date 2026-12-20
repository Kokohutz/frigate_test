"""Site-to-site VPN (WireGuard) support for reaching cameras on remote networks."""

from typing import Optional

from frigate.vpn.manager import VpnError, VpnManager

_manager: Optional[VpnManager] = None


def get_vpn_manager() -> VpnManager:
    global _manager
    if _manager is None:
        _manager = VpnManager()
    return _manager


__all__ = ["VpnError", "VpnManager", "get_vpn_manager"]
