import axios, { AxiosError } from "axios";
import type { TFunction } from "i18next";
import { VpnMessageDetails, VpnTunnel } from "@/types/vpn";

/**
 * Server VPN messages are English text plus an optional stable code and
 * parameters; show the translation for the code when there is one.
 */
export function vpnMessage(
  t: TFunction,
  text: string,
  details?: VpnMessageDetails | undefined,
): string {
  if (!details?.code) return text;
  return t(`vpn.server.${details.code}`, {
    ns: "views/settings",
    ...(details.params ?? {}),
    defaultValue: text,
  });
}

const COMPOSE_CODES = ["no_net_admin", "no_tun", "ipsec_no_tun", "wg_no_tun"];

/** Whether the container only lacks what a few lines in docker-compose give it. */
export function isMissingInCompose(details?: VpnMessageDetails[]): boolean {
  return (details ?? []).some((d) => COMPOSE_CODES.includes(d?.code ?? ""));
}

/** Translate a list of messages with their parallel details list. */
export function vpnMessages(
  t: TFunction,
  texts: string[] | undefined,
  details?: VpnMessageDetails[],
): string[] {
  return (texts ?? []).map((text, i) => vpnMessage(t, text, details?.[i]));
}

export function apiErrorMessage(
  err: unknown,
  fallback: string,
  t?: TFunction,
): string {
  const e = err as AxiosError<{
    message?: string;
    detail?: unknown;
    code?: string;
    params?: Record<string, unknown>;
  }>;
  const data = e?.response?.data;
  if (data?.message)
    return t ? vpnMessage(t, data.message, data) : data.message;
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

function ipv4ToInt(ip: string): number | null {
  const parts = ip.split(".");
  if (parts.length !== 4) return null;
  let n = 0;
  for (const p of parts) {
    if (!/^\d{1,3}$/.test(p) || Number(p) > 255) return null;
    n = n * 256 + Number(p);
  }
  return n;
}

/** Whether an IPv4 address is inside a CIDR such as 192.168.50.0/24. */
export function ipv4InCidr(ip: string, cidr: string): boolean {
  const [net, bitsRaw] = cidr.split("/");
  const addr = ipv4ToInt(ip);
  const base = ipv4ToInt(net);
  const bits = bitsRaw === undefined ? 32 : Number(bitsRaw);
  if (addr === null || base === null || !(bits >= 0 && bits <= 32)) {
    return false;
  }
  // compare the network prefixes; plain arithmetic because JS bitwise
  // operators are signed 32-bit
  const size = 2 ** (32 - bits);
  return Math.floor(addr / size) === Math.floor(base / size);
}

const DEFAULT_PORTS: Record<string, number> = {
  rtsp: 554,
  rtsps: 322,
  rtmp: 1935,
  rtmps: 443,
  http: 80,
  https: 443,
};

/**
 * Host and port of a stream URL such as rtsp://user:pass@10.0.0.5:8554/live,
 * falling back to the scheme's default port. Handles go2rtc/ffmpeg prefixes
 * ("ffmpeg:rtsp://...") and bracketed IPv6 hosts.
 */
export function streamEndpoint(
  url: string | undefined,
): { host: string; port: number } | null {
  const m = (url ?? "")
    .trim()
    .match(
      /^(?:[a-z0-9]+:)?([a-z][a-z0-9+.-]*):\/\/(?:[^/]*@)?(\[[^\]]+\]|[^:/?#]+)(?::(\d+))?/i,
    );
  if (!m) return null;
  const scheme = m[1].toLowerCase();
  const port = m[3] ? Number(m[3]) : DEFAULT_PORTS[scheme];
  if (!port || port > 65535) return null;
  return { host: m[2].replace(/^\[|\]$/g, ""), port };
}

function hostOf(url: string): string | null {
  // ffmpeg / go2rtc sources may carry a prefix such as "ffmpeg:"
  const m = url.match(
    /^(?:[a-z0-9]+:)?[a-z][a-z0-9+.-]*:\/\/(?:[^/]*@)?([^:/?#]+)/i,
  );
  return m ? m[1] : null;
}

type CameraSources = {
  cameras: Record<string, { ffmpeg?: { inputs?: { path?: string }[] } }>;
  go2rtc?: { streams?: Record<string, string | string[]> };
};

/**
 * Cameras whose stream sources point at an address inside one of the
 * tunnel's subnets, following restream URLs into go2rtc's sources.
 */
export function camerasUsingTunnel(
  config: CameraSources | undefined,
  tunnel: Pick<VpnTunnel, "allowed_ips">,
): string[] {
  if (!config) return [];
  const streams = config.go2rtc?.streams ?? {};
  const inTunnel = (url: string) => {
    const host = hostOf(url);
    return !!host && tunnel.allowed_ips.some((c) => ipv4InCidr(host, c));
  };
  const sourcesFor = (path: string): string[] => {
    const restream = path.match(
      /^rtsp:\/\/(?:127\.0\.0\.1|localhost):8554\/([^?/]+)/,
    );
    if (restream && streams[restream[1]] !== undefined) {
      const src = streams[restream[1]];
      return Array.isArray(src) ? src : [src];
    }
    return [path];
  };
  return Object.entries(config.cameras)
    .filter(([, cam]) =>
      (cam.ffmpeg?.inputs ?? []).some((input) =>
        sourcesFor(input.path ?? "").some(inTunnel),
      ),
    )
    .map(([name]) => name)
    .sort();
}
