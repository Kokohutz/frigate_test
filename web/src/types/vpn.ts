export type VpnType = "wireguard" | "openvpn";

export type VpnCapabilities = {
  supported: boolean;
  net_admin: boolean;
  tools: Record<string, boolean>;
  reasons: string[];
  /** Codes for translating ``reasons`` (same order). */
  reason_details?: VpnMessageDetails[];
  /** Per tunnel type; absent from older servers. */
  types?: Record<
    VpnType,
    {
      supported: boolean;
      reasons: string[];
      reason_details?: VpnMessageDetails[];
    }
  >;
};

export type VpnMessageDetails = {
  code?: string;
  params?: Record<string, unknown>;
} | null;

export type VpnTunnelStatus = {
  up: boolean;
  connected: boolean;
  /** WireGuard: last handshake. OpenVPN: when the connection was made. */
  latest_handshake: number | null;
  rx_bytes: number;
  tx_bytes: number;
  /** OpenVPN only: CONNECTING, WAIT, AUTH, GET_CONFIG, CONNECTED, ... */
  state?: string | null;
  /** OpenVPN only: address assigned by the server. */
  tunnel_address?: string | null;
};

type VpnTunnelCommon = {
  name: string;
  interface: string;
  endpoint: string;
  allowed_ips: string[];
  autostart: boolean;
  status: VpnTunnelStatus;
};

export type WireGuardTunnel = VpnTunnelCommon & {
  type?: "wireguard";
  address: string;
  peer_public_key: string;
  persistent_keepalive: number;
  mtu: number | null;
  public_key: string;
  has_preshared_key: boolean;
};

export type OpenVpnTunnel = VpnTunnelCommon & {
  type: "openvpn";
  remotes: string[];
  username: string | null;
  has_password: boolean;
  needs_credentials: boolean;
  has_client_certificate: boolean;
};

export type VpnTunnel = WireGuardTunnel | OpenVpnTunnel;

export const isOpenVpn = (t: VpnTunnel): t is OpenVpnTunnel =>
  t.type === "openvpn";

export type OpenVpnInspectResult = {
  success: boolean;
  remotes: string[];
  routes: string[];
  needs_credentials: boolean;
  warnings: string[];
  warning_details?: VpnMessageDetails[];
};

export type VpnTestResult = {
  success: boolean;
  reachable: boolean;
  address?: string;
  via_tunnel?: boolean;
  latency_ms?: number;
  error?: string;
  error_details?: VpnMessageDetails;
  tunnel_up?: boolean;
};

export const VPN_TUNNEL_NAME_RE = /^[a-z0-9][a-z0-9_-]{0,11}$/;
