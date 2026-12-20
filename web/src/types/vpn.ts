export type VpnCapabilities = {
  supported: boolean;
  net_admin: boolean;
  tools: Record<string, boolean>;
  reasons: string[];
};

export type VpnTunnelStatus = {
  up: boolean;
  connected: boolean;
  latest_handshake: number | null;
  rx_bytes: number;
  tx_bytes: number;
};

export type VpnTunnel = {
  name: string;
  interface: string;
  address: string;
  peer_public_key: string;
  endpoint: string;
  allowed_ips: string[];
  persistent_keepalive: number;
  mtu: number | null;
  autostart: boolean;
  public_key: string;
  has_preshared_key: boolean;
  status: VpnTunnelStatus;
};

export type VpnTestResult = {
  success: boolean;
  reachable: boolean;
  address?: string;
  via_tunnel?: boolean;
  latency_ms?: number;
  error?: string;
  tunnel_up?: boolean;
};

export const VPN_TUNNEL_NAME_RE = /^[a-z0-9][a-z0-9_-]{0,11}$/;
