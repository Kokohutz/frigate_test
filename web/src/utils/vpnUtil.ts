import axios, { AxiosError } from "axios";
import { VpnTunnel } from "@/types/vpn";

export function apiErrorMessage(err: unknown, fallback: string): string {
  const e = err as AxiosError<{ message?: string; detail?: unknown }>;
  const data = e?.response?.data;
  if (data?.message) return data.message;
  if (Array.isArray(data?.detail)) {
    return (data.detail as { msg?: string }[])
      .map((d) => d.msg)
      .filter(Boolean)
      .join("; ");
  }
  return err instanceof Error && !e?.response ? err.message : fallback;
}

/** Start a tunnel (and mark it autostart) if it isn't up yet. */
export async function ensureTunnelUp(name: string): Promise<void> {
  const { data } = await axios.get<VpnTunnel[]>("vpn/tunnels");
  const tunnel = Array.isArray(data) ? data.find((t) => t.name === name) : null;
  if (!tunnel) {
    throw new Error(`VPN tunnel '${name}' not found`);
  }
  if (!tunnel.status?.up || !tunnel.autostart) {
    // persist: cameras behind this tunnel must survive an Argus restart.
    await axios.post(`vpn/tunnels/${name}/up`, { persist: true });
  }
}
