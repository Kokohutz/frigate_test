import { useCallback, useEffect, useRef, useState } from "react";
import useSWR from "swr";
import axios from "axios";
import {
  apiErrorMessage,
  camerasUsingTunnel,
  vpnMessage,
  vpnMessages,
} from "@/utils/vpnUtil";
import { getUnitSizeFromBytes } from "@/utils/storageUtil";
import { FrigateConfig } from "@/types/frigateConfig";
import copy from "copy-to-clipboard";
import { toast } from "sonner";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import {
  LuCopy,
  LuPencil,
  LuPlus,
  LuShieldAlert,
  LuTrash2,
  LuTriangleAlert,
  LuUpload,
} from "react-icons/lu";
import { Button, buttonVariants } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { cn } from "@/lib/utils";
import Field from "./Field";
import IpsecFields from "./IpsecFields";
import VpnComposeHelp from "./VpnComposeHelp";
import { isComplete, NEW_IPSEC, toSettings, valuesOf } from "./ipsec";
import {
  OpenVpnInspectResult,
  VPN_TUNNEL_NAME_RE,
  VpnCapabilities,
  VpnTunnel,
  VpnTunnelStatus,
  VpnType,
  isIpsec,
  isOpenVpn,
  isWireGuard,
  VpnMessageDetails,
} from "@/types/vpn";

const MAX_PROFILE_BYTES = 65536;

const splitList = (value: string) =>
  value
    .split(/[\s,]+/)
    .map((v) => v.trim())
    .filter(Boolean);

const typeOf = (tunnel: VpnTunnel): VpnType => tunnel.type ?? "wireguard";

export function TunnelStatusBadge({
  status,
  type = "wireguard",
}: {
  status?: VpnTunnelStatus;
  type?: VpnType;
}) {
  const { t } = useTranslation(["views/settings"]);
  const state = !status?.up
    ? "down"
    : status.connected
      ? "connected"
      : type === "wireguard"
        ? "waiting"
        : "connecting";
  return (
    <span className="flex items-center gap-1.5 text-xs">
      <span
        aria-hidden
        className={cn(
          "size-2 rounded-full",
          state === "connected" && "bg-success",
          (state === "waiting" || state === "connecting") &&
            "animate-pulse bg-yellow-500",
          state === "down" && "bg-muted-foreground",
        )}
      />
      {t(`vpn.status.${state}`)}
    </span>
  );
}

function agoParts(seconds: number) {
  if (seconds < 120) return { unit: "Seconds", count: seconds };
  if (seconds < 7200)
    return { unit: "Minutes", count: Math.round(seconds / 60) };
  return { unit: "Hours", count: Math.round(seconds / 3600) };
}

function TunnelDetails({
  tunnel,
  cameras,
}: {
  tunnel: VpnTunnel;
  cameras: string[];
}) {
  const { t } = useTranslation(["views/settings"]);
  const status = tunnel.status;
  const isConnection = !isWireGuard(tunnel);
  const parts: string[] = [];
  if (status?.up) {
    if (status.latest_handshake) {
      const { unit, count } = agoParts(
        Math.max(0, Math.round(Date.now() / 1000 - status.latest_handshake)),
      );
      parts.push(
        t(`vpn.details.${isConnection ? "connected" : "handshake"}${unit}`, {
          count,
        }),
      );
    } else {
      parts.push(
        isConnection
          ? t("vpn.details.connecting")
          : t("vpn.details.noHandshake"),
      );
    }
    if (status.tunnel_address) {
      parts.push(t("vpn.details.address", { address: status.tunnel_address }));
    }
    parts.push(
      t("vpn.details.traffic", {
        rx: getUnitSizeFromBytes(status.rx_bytes),
        tx: getUnitSizeFromBytes(status.tx_bytes),
      }),
    );
  }
  parts.push(
    cameras.length
      ? t("vpn.details.usedBy", { cameras: cameras.join(", ") })
      : t("vpn.details.unused"),
  );
  return (
    <div className="text-xs text-muted-foreground">
      {parts.join(" · ")}
      {status?.up && status.problem && (
        <div className="mt-1 text-yellow-600 dark:text-yellow-400">
          {vpnMessage(t, status.problem, status.problem_details)}
        </div>
      )}
    </div>
  );
}

function CopyField({ label, value }: { label: string; value: string }) {
  const { t } = useTranslation(["views/settings"]);
  return (
    <div className="space-y-1">
      <Label className="text-xs text-muted-foreground">{label}</Label>
      <div className="flex items-center gap-2">
        <code className="flex-1 truncate rounded bg-secondary px-2 py-1 text-xs">
          {value}
        </code>
        <Button
          type="button"
          size="sm"
          variant="ghost"
          aria-label={t("vpn.copy")}
          onClick={async () => {
            if (await copy(value)) {
              toast.success(t("vpn.copied"));
            }
          }}
        >
          <LuCopy className="size-4" />
        </Button>
      </div>
    </div>
  );
}

function TypeUnavailable({
  reasons,
  reason_details: details,
}: {
  reasons: string[];
  reason_details?: VpnMessageDetails[];
}) {
  const { t } = useTranslation(["views/settings"]);
  return (
    <div className="space-y-2 text-xs">
      <div
        role="status"
        className="flex gap-2 text-yellow-600 dark:text-yellow-400"
      >
        <LuTriangleAlert className="mt-0.5 size-4 shrink-0" />
        <span>
          {vpnMessages(t, reasons, details).join(" ")}{" "}
          {t("vpn.unsupported.canStillConfigure")}
        </span>
      </div>
      <VpnComposeHelp reasons={details} />
    </div>
  );
}

/** Debounced server-side check of a pasted .ovpn profile. */
function useOpenVpnInspect(profile: string, t: TFunction) {
  const [result, setResult] = useState<OpenVpnInspectResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);

  useEffect(() => {
    setResult(null);
    setError(null);
    if (!profile.trim()) {
      setChecking(false);
      return;
    }
    let cancelled = false;
    setChecking(true);
    const timer = setTimeout(() => {
      axios
        .post<OpenVpnInspectResult>("vpn/openvpn/inspect", { profile })
        .then((res) => !cancelled && setResult(res.data))
        .catch((err) => !cancelled && setError(apiErrorMessage(err, "", t)))
        .finally(() => !cancelled && setChecking(false));
    }, 400);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [profile, t]);

  return { result, error, checking };
}

type AddTunnelFormProps = {
  existing: string[];
  caps?: VpnCapabilities;
  onCreated: (tunnel: VpnTunnel) => void;
  onCancel: () => void;
};

function AddTunnelForm({
  existing,
  caps,
  onCreated,
  onCancel,
}: AddTunnelFormProps) {
  const { t } = useTranslation(["views/settings"]);
  const [type, setType] = useState<VpnType>("wireguard");
  const [mode, setMode] = useState<"manual" | "import">("import");
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState("");
  const [endpoint, setEndpoint] = useState("");
  const [peerKey, setPeerKey] = useState("");
  const [address, setAddress] = useState("10.8.0.2/32");
  const [subnets, setSubnets] = useState("");
  const [psk, setPsk] = useState("");
  const [keepalive, setKeepalive] = useState("25");
  const [conf, setConf] = useState("");
  const [profile, setProfile] = useState("");
  const [profileFile, setProfileFile] = useState<string | null>(null);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [ipsec, setIpsec] = useState(NEW_IPSEC);
  const [autostart, setAutostart] = useState(true);
  const fileRef = useRef<HTMLInputElement>(null);
  const inspect = useOpenVpnInspect(type === "openvpn" ? profile : "", t);

  const nameError = !name
    ? null
    : !VPN_TUNNEL_NAME_RE.test(name)
      ? t("vpn.form.errors.name")
      : existing.includes(name)
        ? t("vpn.form.errors.nameExists")
        : null;

  const needsCredentials = !!inspect.result?.needs_credentials;
  const profileRoutes = inspect.result?.routes ?? [];
  const typeCaps = caps?.types?.[type];

  const canSubmit =
    !!name &&
    !nameError &&
    (type === "openvpn"
      ? !!inspect.result &&
        (!needsCredentials || (!!username.trim() && !!password)) &&
        (splitList(subnets).length > 0 || profileRoutes.length > 0)
      : type === "ipsec"
        ? isComplete(ipsec) && splitList(subnets).length > 0
        : mode === "import"
          ? conf.trim().length > 0
          : !!endpoint &&
            !!peerKey &&
            !!address &&
            splitList(subnets).length > 0);

  const loadFile = useCallback(
    async (file: File | undefined) => {
      if (!file) return;
      if (file.size > MAX_PROFILE_BYTES) {
        toast.error(t("vpn.form.errors.profileTooLarge"));
        return;
      }
      setProfile(await file.text());
      setProfileFile(file.name);
      if (!name) {
        const base = file.name
          .replace(/\.(ovpn|conf)$/i, "")
          .toLowerCase()
          .replace(/[^a-z0-9_-]/g, "")
          .slice(0, 12);
        if (VPN_TUNNEL_NAME_RE.test(base)) setName(base);
      }
    },
    [name, t],
  );

  const submit = useCallback(async () => {
    setBusy(true);
    try {
      let res;
      if (type === "openvpn") {
        res = await axios.post("vpn/tunnels/openvpn", {
          name,
          profile,
          username: username.trim() || undefined,
          password: password || undefined,
          allowed_ips: splitList(subnets).length
            ? splitList(subnets)
            : undefined,
          autostart,
        });
      } else if (type === "ipsec") {
        res = await axios.post("vpn/tunnels/ipsec", {
          name,
          ...toSettings(ipsec),
          allowed_ips: splitList(subnets),
          autostart,
        });
      } else if (mode === "import") {
        res = await axios.post("vpn/tunnels/import", {
          name,
          config: conf,
          autostart,
          allowed_ips: splitList(subnets).length
            ? splitList(subnets)
            : undefined,
        });
      } else {
        res = await axios.post("vpn/tunnels", {
          name,
          endpoint: endpoint.trim(),
          peer_public_key: peerKey.trim(),
          address: address.trim(),
          allowed_ips: splitList(subnets),
          persistent_keepalive: Number(keepalive) || 0,
          preshared_key: psk.trim() || undefined,
          autostart,
        });
      }
      for (const w of vpnMessages(
        t,
        res.data.warnings,
        res.data.warning_details,
      )) {
        toast.warning(w);
      }
      toast.success(t("vpn.toast.created", { name }));
      // Clear secrets from component state as soon as they've been sent.
      setConf("");
      setPsk("");
      setProfile("");
      setPassword("");
      setIpsec(NEW_IPSEC);
      onCreated(res.data.tunnel as VpnTunnel);
    } catch (err) {
      toast.error(apiErrorMessage(err, t("vpn.toast.createFailed"), t));
    } finally {
      setBusy(false);
    }
  }, [
    type,
    mode,
    name,
    conf,
    profile,
    username,
    password,
    autostart,
    subnets,
    endpoint,
    peerKey,
    address,
    keepalive,
    psk,
    ipsec,
    onCreated,
    t,
  ]);

  const cancel = () => {
    setConf("");
    setPsk("");
    setProfile("");
    setPassword("");
    setIpsec(NEW_IPSEC);
    onCancel();
  };

  const subnetsHelp =
    type === "openvpn"
      ? profileRoutes.length
        ? t("vpn.form.subnetsOpenVpnRoutesHelp", {
            routes: profileRoutes.join(", "),
          })
        : t("vpn.form.subnetsHelp")
      : type === "wireguard" && mode === "import"
        ? t("vpn.form.subnetsImportHelp")
        : t("vpn.form.subnetsHelp");

  return (
    <section
      aria-label={t("vpn.form.title")}
      className="space-y-4 rounded-lg bg-secondary p-4"
    >
      <div className="text-sm font-medium">{t("vpn.form.title")}</div>

      <div className="space-y-2">
        <Label>{t("vpn.form.type")}</Label>
        <RadioGroup
          value={type}
          onValueChange={(v) => setType(v as VpnType)}
          className="flex flex-wrap gap-x-6 gap-y-2"
        >
          {(["wireguard", "openvpn", "ipsec"] as const).map((opt) => (
            <div key={opt} className="flex items-center gap-2">
              <RadioGroupItem
                value={opt}
                id={`vpn-type-${opt}`}
                className={
                  type === opt
                    ? "bg-selected from-selected/50 to-selected/90 text-selected"
                    : "bg-background from-background/50 to-background/90 text-background"
                }
              />
              <label
                htmlFor={`vpn-type-${opt}`}
                className="cursor-pointer text-sm"
              >
                {t(`vpn.types.${opt}`)}
              </label>
            </div>
          ))}
        </RadioGroup>
        {typeCaps && !typeCaps.supported && caps?.supported && (
          <TypeUnavailable {...typeCaps} />
        )}
      </div>

      <Field
        id="vpn-name"
        label={t("vpn.form.name")}
        error={nameError}
        help={t("vpn.form.nameHelp")}
      >
        <Input
          id="vpn-name"
          className="h-8"
          placeholder="branch1"
          value={name}
          maxLength={12}
          onChange={(e) => setName(e.target.value.toLowerCase())}
        />
      </Field>

      {type === "wireguard" ? (
        <Tabs value={mode} onValueChange={(v) => setMode(v as typeof mode)}>
          <TabsList>
            <TabsTrigger value="import">{t("vpn.form.importTab")}</TabsTrigger>
            <TabsTrigger value="manual">{t("vpn.form.manualTab")}</TabsTrigger>
          </TabsList>

          <TabsContent value="import">
            <Field
              id="vpn-conf"
              label={t("vpn.form.config")}
              help={t("vpn.form.configHelp")}
            >
              <Textarea
                id="vpn-conf"
                className="min-h-40 bg-background font-mono text-xs"
                placeholder={
                  "[Interface]\nPrivateKey = …\nAddress = 10.8.0.2/32\n\n[Peer]\nPublicKey = …\nEndpoint = vpn.example.com:51820\nAllowedIPs = 192.168.50.0/24"
                }
                value={conf}
                onChange={(e) => setConf(e.target.value)}
                spellCheck={false}
                autoComplete="off"
              />
            </Field>
          </TabsContent>

          <TabsContent value="manual" className="space-y-3">
            <div className="grid gap-3 sm:grid-cols-2">
              <Field id="vpn-endpoint" label={t("vpn.form.endpoint")}>
                <Input
                  id="vpn-endpoint"
                  className="h-8"
                  placeholder="vpn.example.com:51820"
                  value={endpoint}
                  onChange={(e) => setEndpoint(e.target.value)}
                />
              </Field>
              <Field id="vpn-address" label={t("vpn.form.address")}>
                <Input
                  id="vpn-address"
                  className="h-8"
                  value={address}
                  onChange={(e) => setAddress(e.target.value)}
                />
              </Field>
            </div>
            <Field id="vpn-peer" label={t("vpn.form.peerPublicKey")}>
              <Input
                id="vpn-peer"
                className="h-8 font-mono text-xs"
                value={peerKey}
                onChange={(e) => setPeerKey(e.target.value)}
              />
            </Field>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field id="vpn-psk" label={t("vpn.form.presharedKey")}>
                <Input
                  id="vpn-psk"
                  type="password"
                  className="h-8 font-mono text-xs"
                  autoComplete="off"
                  value={psk}
                  onChange={(e) => setPsk(e.target.value)}
                />
              </Field>
              <Field id="vpn-keepalive" label={t("vpn.form.keepalive")}>
                <Input
                  id="vpn-keepalive"
                  className="h-8"
                  inputMode="numeric"
                  value={keepalive}
                  onChange={(e) => setKeepalive(e.target.value)}
                />
              </Field>
            </div>
            <p className="text-xs text-muted-foreground">
              {t("vpn.form.manualHelp")}
            </p>
          </TabsContent>
        </Tabs>
      ) : type === "ipsec" ? (
        <IpsecFields id="vpn-ipsec" values={ipsec} onChange={setIpsec} />
      ) : (
        <div className="space-y-3">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Label htmlFor="vpn-ovpn">{t("vpn.form.profile")}</Label>
              <div className="flex min-w-0 items-center gap-2">
                {profileFile && (
                  <span className="truncate text-xs text-muted-foreground">
                    {profileFile}
                  </span>
                )}
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  className="h-7 gap-1.5"
                  onClick={() => fileRef.current?.click()}
                >
                  <LuUpload className="size-3.5" />
                  {t("vpn.form.chooseFile")}
                </Button>
              </div>
            </div>
            <input
              ref={fileRef}
              type="file"
              accept=".ovpn,.conf,text/plain"
              className="sr-only"
              tabIndex={-1}
              aria-hidden
              onChange={(e) => {
                loadFile(e.target.files?.[0]);
                e.target.value = "";
              }}
            />
            <Textarea
              id="vpn-ovpn"
              className="min-h-40 bg-background font-mono text-xs"
              placeholder={
                "client\nremote vpn.example.com 1194\nproto udp\n<ca>\n-----BEGIN CERTIFICATE-----\n…\n</ca>"
              }
              value={profile}
              onChange={(e) => {
                setProfile(e.target.value);
                setProfileFile(null);
              }}
              spellCheck={false}
              autoComplete="off"
            />
            <div aria-live="polite" className="text-xs">
              {inspect.checking ? (
                <span className="text-muted-foreground">
                  {t("vpn.form.checkingProfile")}
                </span>
              ) : inspect.error ? (
                <span className="text-destructive">{inspect.error}</span>
              ) : inspect.result ? (
                <div className="space-y-1">
                  <div className="text-muted-foreground">
                    {t("vpn.form.profileServer", {
                      server: inspect.result.remotes.join(", "),
                    })}
                    {needsCredentials && ` · ${t("vpn.form.profileSignIn")}`}
                  </div>
                  {vpnMessages(
                    t,
                    inspect.result.warnings,
                    inspect.result.warning_details,
                  ).map((w) => (
                    <div
                      key={w}
                      className="text-yellow-600 dark:text-yellow-400"
                    >
                      {w}
                    </div>
                  ))}
                </div>
              ) : (
                <span className="text-muted-foreground">
                  {t("vpn.form.profileHelp")}
                </span>
              )}
            </div>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field
              id="vpn-username"
              label={
                needsCredentials
                  ? t("vpn.form.username")
                  : t("vpn.form.usernameOptional")
              }
            >
              <Input
                id="vpn-username"
                className="h-8"
                autoComplete="off"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
              />
            </Field>
            <Field
              id="vpn-password"
              label={
                needsCredentials
                  ? t("vpn.form.password")
                  : t("vpn.form.passwordOptional")
              }
            >
              <Input
                id="vpn-password"
                type="password"
                className="h-8"
                autoComplete="new-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </Field>
          </div>
        </div>
      )}

      <Field id="vpn-subnets" label={t("vpn.form.subnets")} help={subnetsHelp}>
        <Input
          id="vpn-subnets"
          className="h-8"
          placeholder={
            type === "openvpn" && profileRoutes.length
              ? profileRoutes.join(", ")
              : "192.168.50.0/24"
          }
          value={subnets}
          onChange={(e) => setSubnets(e.target.value)}
        />
      </Field>

      <div className="flex items-center justify-between gap-4">
        <Label htmlFor="vpn-autostart" className="text-sm">
          {t("vpn.form.autostart")}
        </Label>
        <Switch
          id="vpn-autostart"
          checked={autostart}
          onCheckedChange={setAutostart}
        />
      </div>

      <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        <Button type="button" variant="outline" onClick={cancel}>
          {t("button.cancel", { ns: "common" })}
        </Button>
        <Button
          type="button"
          variant="select"
          disabled={!canSubmit || busy}
          onClick={submit}
          className="gap-2"
        >
          {busy && <ActivityIndicator className="size-4" />}
          {t("vpn.form.save")}
        </Button>
      </div>
    </section>
  );
}

function EditTunnelForm({
  tunnel,
  onSaved,
  onCancel,
}: {
  tunnel: VpnTunnel;
  onSaved: () => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation(["views/settings"]);
  const openvpn = isOpenVpn(tunnel);
  const [subnets, setSubnets] = useState(tunnel.allowed_ips.join(", "));
  const [autostart, setAutostart] = useState(tunnel.autostart);
  const [username, setUsername] = useState(
    openvpn ? (tunnel.username ?? "") : "",
  );
  const [password, setPassword] = useState("");
  const saved = isIpsec(tunnel) ? tunnel : undefined;
  const [ipsec, setIpsec] = useState(() => (saved ? valuesOf(saved) : null));
  const [busy, setBusy] = useState(false);

  const save = useCallback(async () => {
    setBusy(true);
    try {
      const common = { allowed_ips: splitList(subnets), autostart };
      const body: Record<string, unknown> = ipsec
        ? { ipsec: { ...toSettings(ipsec), ...common } }
        : common;
      if (openvpn) {
        if (username.trim()) body.username = username.trim();
        if (password) body.password = password;
      }
      await axios.put(`vpn/tunnels/${tunnel.name}`, body);
      setPassword("");
      toast.success(t("vpn.toast.updated", { name: tunnel.name }));
      onSaved();
    } catch (err) {
      toast.error(apiErrorMessage(err, t("vpn.toast.updateFailed"), t));
    } finally {
      setBusy(false);
    }
  }, [
    subnets,
    autostart,
    openvpn,
    username,
    password,
    ipsec,
    tunnel.name,
    onSaved,
    t,
  ]);

  const id = (f: string) => `vpn-edit-${tunnel.name}-${f}`;

  return (
    <div className="space-y-3 border-t border-secondary pt-3">
      {ipsec && (
        <IpsecFields
          id={id("ipsec")}
          values={ipsec}
          saved={saved}
          onChange={setIpsec}
        />
      )}
      <Field
        id={id("subnets")}
        label={t("vpn.form.subnets")}
        help={tunnel.status?.up ? t("vpn.edit.reconnects") : undefined}
      >
        <Input
          id={id("subnets")}
          className="h-8"
          value={subnets}
          onChange={(e) => setSubnets(e.target.value)}
        />
      </Field>
      {openvpn && (
        <div className="grid gap-3 sm:grid-cols-2">
          <Field id={id("user")} label={t("vpn.form.username")}>
            <Input
              id={id("user")}
              className="h-8"
              autoComplete="off"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
            />
          </Field>
          <Field
            id={id("pass")}
            label={t("vpn.form.password")}
            help={tunnel.has_password ? t("vpn.edit.passwordKept") : undefined}
          >
            <Input
              id={id("pass")}
              type="password"
              className="h-8"
              autoComplete="new-password"
              placeholder={tunnel.has_password ? "••••••••" : undefined}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </Field>
        </div>
      )}
      <div className="flex items-center justify-between gap-4">
        <Label htmlFor={id("autostart")} className="text-sm">
          {t("vpn.form.autostart")}
        </Label>
        <Switch
          id={id("autostart")}
          checked={autostart}
          onCheckedChange={setAutostart}
        />
      </div>
      <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => {
            setPassword("");
            onCancel();
          }}
        >
          {t("button.cancel", { ns: "common" })}
        </Button>
        <Button
          type="button"
          size="sm"
          variant="select"
          className="gap-2"
          disabled={
            busy ||
            splitList(subnets).length === 0 ||
            (ipsec !== null && !isComplete(ipsec, saved))
          }
          onClick={save}
        >
          {busy && <ActivityIndicator className="size-4" />}
          {t("button.save", { ns: "common" })}
        </Button>
      </div>
    </div>
  );
}

type VpnTunnelsManagerProps = {
  /** Called after a tunnel is created (e.g. to select it in the wizard). */
  onCreated?: (tunnel: VpnTunnel) => void;
  /** Hide the intro paragraph when the surrounding page already shows it. */
  showDescription?: boolean;
};

export default function VpnTunnelsManager({
  onCreated,
  showDescription = true,
}: VpnTunnelsManagerProps) {
  const { t } = useTranslation(["views/settings", "common"]);
  const { data: caps } = useSWR<VpnCapabilities>("vpn/status");
  const { data: config } = useSWR<FrigateConfig>("config");
  const { data: tunnels, mutate } = useSWR<VpnTunnel[]>("vpn/tunnels", {
    refreshInterval: 5000,
  });
  const [busy, setBusy] = useState<string | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [justCreated, setJustCreated] = useState<VpnTunnel | null>(null);
  const [pendingDelete, setPendingDelete] = useState<VpnTunnel | null>(null);

  const action = useCallback(
    async (name: string, verb: "up" | "down" | "delete") => {
      setBusy(name);
      try {
        if (verb === "delete") {
          await axios.delete(`vpn/tunnels/${name}`);
          toast.success(t("vpn.toast.deleted", { name }));
          setJustCreated((jc) => (jc?.name === name ? null : jc));
        } else {
          await axios.post(`vpn/tunnels/${name}/${verb}`, {});
        }
        await mutate();
      } catch (err) {
        toast.error(apiErrorMessage(err, t("vpn.toast.actionFailed"), t));
        await mutate();
      } finally {
        setBusy(null);
      }
    },
    [mutate, t],
  );

  const list = Array.isArray(tunnels) ? tunnels : [];
  const pendingUsers = pendingDelete
    ? camerasUsingTunnel(config, pendingDelete)
    : [];
  const supportedFor = (tunnel: VpnTunnel) =>
    caps?.types ? caps.types[typeOf(tunnel)].supported : !!caps?.supported;

  return (
    <div className="space-y-4">
      {showDescription && (
        <p className="text-sm text-muted-foreground">{t("vpn.description")}</p>
      )}

      {caps && !caps.supported && (
        <div
          role="status"
          className="flex gap-3 rounded-lg border border-yellow-500/40 bg-yellow-500/10 p-3 text-sm"
        >
          <LuShieldAlert className="mt-0.5 size-4 shrink-0 text-yellow-500" />
          <div className="min-w-0 flex-1 space-y-1">
            <div className="font-medium">{t("vpn.unsupported.title")}</div>
            {vpnMessages(t, caps.reasons, caps.reason_details).map((r) => (
              <div key={r} className="text-muted-foreground">
                {r}
              </div>
            ))}
            <VpnComposeHelp reasons={caps.reason_details} />
            <div className="text-muted-foreground">
              {t("vpn.unsupported.canStillConfigure")}
            </div>
          </div>
        </div>
      )}

      {justCreated && isWireGuard(justCreated) && (
        <div
          role="status"
          className="space-y-2 rounded-lg border border-success/40 bg-success/10 p-3"
        >
          <div className="text-sm font-medium">
            {t("vpn.created.title", { name: justCreated.name })}
          </div>
          <p className="text-xs text-muted-foreground">
            {t("vpn.created.addPeer")}
          </p>
          <CopyField
            label={t("vpn.publicKey")}
            value={justCreated.public_key}
          />
        </div>
      )}

      {tunnels === undefined ? (
        <ActivityIndicator className="mx-auto size-6" />
      ) : list.length === 0 && !showForm ? (
        <div className="flex flex-col items-center gap-3 rounded-lg bg-secondary p-6 text-center">
          <div className="text-sm font-medium">{t("vpn.emptyTitle")}</div>
          <p className="max-w-md text-sm text-muted-foreground">
            {t("vpn.empty")}
          </p>
          <Button
            type="button"
            variant="select"
            className="gap-2"
            onClick={() => setShowForm(true)}
          >
            <LuPlus className="size-4" />
            {t("vpn.addTunnel")}
          </Button>
        </div>
      ) : (
        <ul className="space-y-2">
          {list.map((tunnel) => {
            const type = typeOf(tunnel);
            const isBusy = busy === tunnel.name;
            return (
              <li
                key={tunnel.name}
                className="space-y-3 rounded-lg bg-background_alt p-3"
              >
                <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                      <span className="font-medium">{tunnel.name}</span>
                      <Badge
                        variant="outline"
                        className="px-1.5 py-0 text-[11px] font-normal text-muted-foreground"
                      >
                        {t(`vpn.types.${type}`)}
                      </Badge>
                      <TunnelStatusBadge status={tunnel.status} type={type} />
                    </div>
                    <div className="break-all text-xs text-muted-foreground">
                      {tunnel.endpoint} → {tunnel.allowed_ips.join(", ")}
                    </div>
                    <TunnelDetails
                      tunnel={tunnel}
                      cameras={camerasUsingTunnel(config, tunnel)}
                    />
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    <Button
                      size="sm"
                      variant={tunnel.status?.up ? "outline" : "select"}
                      className="min-w-24 gap-2"
                      disabled={
                        busy !== null ||
                        (!supportedFor(tunnel) && !tunnel.status?.up)
                      }
                      onClick={() =>
                        action(tunnel.name, tunnel.status?.up ? "down" : "up")
                      }
                    >
                      {isBusy && <ActivityIndicator className="size-4" />}
                      {tunnel.status?.up
                        ? t("vpn.disconnect")
                        : t("vpn.connect")}
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      aria-label={t("vpn.edit.label", { name: tunnel.name })}
                      aria-expanded={editing === tunnel.name}
                      disabled={busy !== null}
                      onClick={() =>
                        setEditing((e) =>
                          e === tunnel.name ? null : tunnel.name,
                        )
                      }
                    >
                      <LuPencil className="size-4" />
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      aria-label={t("vpn.delete", { name: tunnel.name })}
                      disabled={busy !== null}
                      onClick={() => setPendingDelete(tunnel)}
                    >
                      <LuTrash2 className="size-4 text-destructive" />
                    </Button>
                  </div>
                </div>
                {editing === tunnel.name && (
                  <EditTunnelForm
                    tunnel={tunnel}
                    onSaved={() => {
                      setEditing(null);
                      mutate();
                    }}
                    onCancel={() => setEditing(null)}
                  />
                )}
                {isWireGuard(tunnel) && (
                  <CopyField
                    label={t("vpn.publicKey")}
                    value={tunnel.public_key}
                  />
                )}
              </li>
            );
          })}
        </ul>
      )}

      {showForm ? (
        <AddTunnelForm
          existing={list.map((tn) => tn.name)}
          caps={caps}
          onCancel={() => setShowForm(false)}
          onCreated={(tunnel) => {
            setShowForm(false);
            setJustCreated(tunnel);
            mutate();
            onCreated?.(tunnel);
          }}
        />
      ) : (
        list.length > 0 && (
          <Button
            type="button"
            variant="outline"
            className="w-full gap-2"
            onClick={() => setShowForm(true)}
          >
            <LuPlus className="size-4" />
            {t("vpn.addTunnel")}
          </Button>
        )
      )}

      <AlertDialog
        open={pendingDelete !== null}
        onOpenChange={(open) => !open && setPendingDelete(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {t("vpn.confirmDeleteTitle", { name: pendingDelete?.name })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {pendingUsers.length
                ? t("vpn.confirmDeleteInUse", {
                    name: pendingDelete?.name,
                    cameras: pendingUsers.join(", "),
                  })
                : t("vpn.confirmDelete", { name: pendingDelete?.name })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>
              {t("button.cancel", { ns: "common" })}
            </AlertDialogCancel>
            <AlertDialogAction
              className={buttonVariants({ variant: "destructive" })}
              onClick={() => {
                if (pendingDelete) action(pendingDelete.name, "delete");
                setPendingDelete(null);
              }}
            >
              {t("vpn.deleteAction")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
