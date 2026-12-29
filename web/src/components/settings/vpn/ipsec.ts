import type { IpsecTunnel } from "@/types/vpn";

/** What somebody enters for an IPsec tunnel. */
export type IpsecValues = {
  server: string;
  version: "ikev2" | "ikev1";
  signIn: "key" | "user";
  sharedKey: string;
  username: string;
  password: string;
  caCertificate: string;
  localId: string;
  remoteId: string;
  address: string;
  /** The number of the Diffie-Hellman group, or nothing for the usual ones. */
  dhGroup: string;
  pfs: boolean;
  isAggressive: boolean;
};

export const NEW_IPSEC: IpsecValues = {
  server: "",
  version: "ikev2",
  signIn: "key",
  sharedKey: "",
  username: "",
  password: "",
  caCertificate: "",
  localId: "",
  remoteId: "",
  address: "",
  dhGroup: "",
  pfs: true,
  isAggressive: false,
};

/** The numbers are those that routers show. The first two are for old ones. */
export const DH_GROUPS = [2, 5, 14, 15, 16, 19, 20, 21, 31];
export const WEAK_DH_GROUPS = [2, 5];

export function needsSharedKey({ signIn, version }: IpsecValues): boolean {
  return signIn === "key" || version === "ikev1";
}

/** Whether everything that's needed is there. The server keeps earlier secrets. */
export function isComplete(values: IpsecValues, saved?: IpsecTunnel): boolean {
  return (
    !!values.server.trim() &&
    (!needsSharedKey(values) ||
      !!values.sharedKey ||
      !!saved?.has_shared_key) &&
    (values.signIn === "key" ||
      (!!values.username.trim() &&
        (!!values.password || !!saved?.has_password)))
  );
}

/** What the server is sent. Secrets that are left out stay as they are. */
export function toSettings(values: IpsecValues) {
  const isUser = values.signIn === "user";
  const isV1 = values.version === "ikev1";

  return {
    server: values.server.trim(),
    version: values.version,
    sign_in: values.signIn,
    shared_key: (needsSharedKey(values) && values.sharedKey) || undefined,
    username: (isUser && values.username.trim()) || null,
    password: (isUser && values.password) || undefined,
    ca_certificate:
      (isUser && !isV1 && values.caCertificate.trim()) || undefined,
    local_id: values.localId.trim() || null,
    remote_id: values.remoteId.trim() || null,
    address: values.address.trim() || null,
    dh_group: values.dhGroup ? Number(values.dhGroup) : null,
    pfs: values.pfs,
    aggressive: isV1 && values.isAggressive,
  };
}

export function valuesOf(tunnel: IpsecTunnel): IpsecValues {
  return {
    ...NEW_IPSEC,
    server: tunnel.server,
    version: tunnel.version,
    signIn: tunnel.sign_in,
    username: tunnel.username ?? "",
    localId: tunnel.local_id ?? "",
    remoteId: tunnel.remote_id ?? "",
    address: tunnel.address ?? "",
    dhGroup: tunnel.dh_group ? String(tunnel.dh_group) : "",
    pfs: tunnel.pfs,
    isAggressive: tunnel.aggressive,
  };
}
