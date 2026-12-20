import { useCallback, useState } from "react";
import useSWR from "swr";
import axios from "axios";
import { apiErrorMessage, camerasUsingTunnel } from "@/utils/vpnUtil";
import { getUnitSizeFromBytes } from "@/utils/storageUtil";
import { FrigateConfig } from "@/types/frigateConfig";
import { toast } from "sonner";
import { useTranslation } from "react-i18next";
import { LuCopy, LuShieldAlert, LuTrash2 } from "react-icons/lu";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { cn } from "@/lib/utils";
import {
  VPN_TUNNEL_NAME_RE,
  VpnCapabilities,
  VpnTunnel,
  VpnTunnelStatus,
} from "@/types/vpn";

const splitList = (value: string) =>
  value
    .split(/[\s,]+/)
    .map((v) => v.trim())
    .filter(Boolean);

export function TunnelStatusBadge({ status }: { status?: VpnTunnelStatus }) {
  const { t } = useTranslation(["views/settings"]);
  const state = !status?.up
    ? "down"
    : status.connected
      ? "connected"
      : "waiting";
  return (
    <span className="flex items-center gap-1.5 text-xs">
      <span
        className={cn(
          "size-2 rounded-full",
          state === "connected" && "bg-success",
          state === "waiting" && "bg-yellow-500",
          state === "down" && "bg-muted-foreground",
        )}
      />
      {t(`vpn.status.${state}`)}
    </span>
  );
}

function TunnelDetails({
  status,
  cameras,
}: {
  status?: VpnTunnelStatus;
  cameras: string[];
}) {
  const { t } = useTranslation(["views/settings"]);
  const parts: string[] = [];
  if (status?.up) {
    if (status.latest_handshake) {
      const ago = Math.max(
        0,
        Math.round(Date.now() / 1000 - status.latest_handshake),
      );
      parts.push(
        ago < 120
          ? t("vpn.details.handshakeSeconds", { count: ago })
          : t("vpn.details.handshakeMinutes", {
              count: Math.round(ago / 60),
            }),
      );
    } else {
      parts.push(t("vpn.details.noHandshake"));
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
    <div className="text-xs text-muted-foreground">{parts.join(" · ")}</div>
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
          onClick={() =>
            navigator.clipboard
              ?.writeText(value)
              .then(() => toast.success(t("vpn.copied")))
              .catch(() => undefined)
          }
        >
          <LuCopy className="size-4" />
        </Button>
      </div>
    </div>
  );
}

type AddTunnelFormProps = {
  existing: string[];
  onCreated: (tunnel: VpnTunnel) => void;
};

function AddTunnelForm({ existing, onCreated }: AddTunnelFormProps) {
  const { t } = useTranslation(["views/settings"]);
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
  const [autostart, setAutostart] = useState(true);

  const nameError = !name
    ? null
    : !VPN_TUNNEL_NAME_RE.test(name)
      ? t("vpn.form.errors.name")
      : existing.includes(name)
        ? t("vpn.form.errors.nameExists")
        : null;

  const canSubmit =
    !!name &&
    !nameError &&
    (mode === "import"
      ? conf.trim().length > 0
      : !!endpoint && !!peerKey && !!address && splitList(subnets).length > 0);

  const submit = useCallback(async () => {
    setBusy(true);
    try {
      const res =
        mode === "import"
          ? await axios.post("vpn/tunnels/import", {
              name,
              config: conf,
              autostart,
              allowed_ips: splitList(subnets).length
                ? splitList(subnets)
                : undefined,
            })
          : await axios.post("vpn/tunnels", {
              name,
              endpoint: endpoint.trim(),
              peer_public_key: peerKey.trim(),
              address: address.trim(),
              allowed_ips: splitList(subnets),
              persistent_keepalive: Number(keepalive) || 0,
              preshared_key: psk.trim() || undefined,
              autostart,
            });
      for (const w of (res.data.warnings as string[] | undefined) ?? []) {
        toast.warning(w);
      }
      toast.success(t("vpn.toast.created", { name }));
      // Clear secrets from component state as soon as they've been sent.
      setConf("");
      setPsk("");
      onCreated(res.data.tunnel as VpnTunnel);
    } catch (err) {
      toast.error(apiErrorMessage(err, t("vpn.toast.createFailed")));
    } finally {
      setBusy(false);
    }
  }, [
    mode,
    name,
    conf,
    autostart,
    subnets,
    endpoint,
    peerKey,
    address,
    keepalive,
    psk,
    onCreated,
    t,
  ]);

  return (
    <div className="space-y-4 rounded-lg border border-secondary p-4">
      <div className="text-sm font-medium">{t("vpn.form.title")}</div>
      <div className="space-y-1">
        <Label htmlFor="vpn-name">{t("vpn.form.name")}</Label>
        <Input
          id="vpn-name"
          className="h-8"
          placeholder="branch1"
          value={name}
          onChange={(e) => setName(e.target.value.toLowerCase())}
        />
        {nameError && <p className="text-xs text-destructive">{nameError}</p>}
      </div>

      <Tabs value={mode} onValueChange={(v) => setMode(v as typeof mode)}>
        <TabsList>
          <TabsTrigger value="import">{t("vpn.form.importTab")}</TabsTrigger>
          <TabsTrigger value="manual">{t("vpn.form.manualTab")}</TabsTrigger>
        </TabsList>

        <TabsContent value="import" className="space-y-2">
          <Label htmlFor="vpn-conf">{t("vpn.form.config")}</Label>
          <Textarea
            id="vpn-conf"
            className="min-h-40 font-mono text-xs"
            placeholder={
              "[Interface]\nPrivateKey = …\nAddress = 10.8.0.2/32\n\n[Peer]\nPublicKey = …\nEndpoint = vpn.example.com:51820\nAllowedIPs = 192.168.50.0/24"
            }
            value={conf}
            onChange={(e) => setConf(e.target.value)}
            spellCheck={false}
            autoComplete="off"
          />
          <p className="text-xs text-muted-foreground">
            {t("vpn.form.configHelp")}
          </p>
        </TabsContent>

        <TabsContent value="manual" className="space-y-3">
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="vpn-endpoint">{t("vpn.form.endpoint")}</Label>
              <Input
                id="vpn-endpoint"
                className="h-8"
                placeholder="vpn.example.com:51820"
                value={endpoint}
                onChange={(e) => setEndpoint(e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="vpn-address">{t("vpn.form.address")}</Label>
              <Input
                id="vpn-address"
                className="h-8"
                value={address}
                onChange={(e) => setAddress(e.target.value)}
              />
            </div>
          </div>
          <div className="space-y-1">
            <Label htmlFor="vpn-peer">{t("vpn.form.peerPublicKey")}</Label>
            <Input
              id="vpn-peer"
              className="h-8 font-mono text-xs"
              value={peerKey}
              onChange={(e) => setPeerKey(e.target.value)}
            />
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="vpn-psk">{t("vpn.form.presharedKey")}</Label>
              <Input
                id="vpn-psk"
                type="password"
                className="h-8 font-mono text-xs"
                autoComplete="off"
                value={psk}
                onChange={(e) => setPsk(e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="vpn-keepalive">{t("vpn.form.keepalive")}</Label>
              <Input
                id="vpn-keepalive"
                className="h-8"
                inputMode="numeric"
                value={keepalive}
                onChange={(e) => setKeepalive(e.target.value)}
              />
            </div>
          </div>
          <p className="text-xs text-muted-foreground">
            {t("vpn.form.manualHelp")}
          </p>
        </TabsContent>
      </Tabs>

      <div className="space-y-1">
        <Label htmlFor="vpn-subnets">{t("vpn.form.subnets")}</Label>
        <Input
          id="vpn-subnets"
          className="h-8"
          placeholder="192.168.50.0/24"
          value={subnets}
          onChange={(e) => setSubnets(e.target.value)}
        />
        <p className="text-xs text-muted-foreground">
          {mode === "import"
            ? t("vpn.form.subnetsImportHelp")
            : t("vpn.form.subnetsHelp")}
        </p>
      </div>

      <div className="flex items-center justify-between">
        <Label htmlFor="vpn-autostart" className="text-sm">
          {t("vpn.form.autostart")}
        </Label>
        <Switch
          id="vpn-autostart"
          checked={autostart}
          onCheckedChange={setAutostart}
        />
      </div>

      <Button
        type="button"
        variant="select"
        className="w-full"
        disabled={!canSubmit || busy}
        onClick={submit}
      >
        {busy ? <ActivityIndicator className="size-4" /> : t("vpn.form.save")}
      </Button>
    </div>
  );
}

type VpnTunnelsManagerProps = {
  /** Called after a tunnel is created (e.g. to select it in the wizard). */
  onCreated?: (tunnel: VpnTunnel) => void;
};

export default function VpnTunnelsManager({
  onCreated,
}: VpnTunnelsManagerProps) {
  const { t } = useTranslation(["views/settings"]);
  const { data: caps } = useSWR<VpnCapabilities>("vpn/status");
  const { data: config } = useSWR<FrigateConfig>("config");
  const { data: tunnels, mutate } = useSWR<VpnTunnel[]>("vpn/tunnels", {
    refreshInterval: 5000,
  });
  const [busy, setBusy] = useState<string | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [justCreated, setJustCreated] = useState<VpnTunnel | null>(null);

  const action = useCallback(
    async (name: string, verb: "up" | "down" | "delete") => {
      setBusy(name);
      try {
        if (verb === "delete") {
          await axios.delete(`vpn/tunnels/${name}`);
          toast.success(t("vpn.toast.deleted", { name }));
        } else {
          await axios.post(`vpn/tunnels/${name}/${verb}`, {});
        }
        await mutate();
      } catch (err) {
        toast.error(apiErrorMessage(err, t("vpn.toast.actionFailed")));
      } finally {
        setBusy(null);
      }
    },
    [mutate, t],
  );

  const list = Array.isArray(tunnels) ? tunnels : [];

  return (
    <div className="space-y-4">
      <p className="text-sm text-muted-foreground">{t("vpn.description")}</p>

      {caps && !caps.supported && (
        <div className="flex gap-3 rounded-lg border border-yellow-500/40 bg-yellow-500/10 p-3 text-sm">
          <LuShieldAlert className="mt-0.5 size-4 shrink-0 text-yellow-500" />
          <div className="space-y-1">
            <div className="font-medium">{t("vpn.unsupported.title")}</div>
            {caps.reasons.map((r) => (
              <div key={r} className="text-muted-foreground">
                {r}
              </div>
            ))}
            <div className="text-muted-foreground">
              {t("vpn.unsupported.canStillConfigure")}
            </div>
          </div>
        </div>
      )}

      {justCreated && (
        <div className="space-y-2 rounded-lg border border-success/40 bg-success/10 p-3">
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
        <div className="rounded-lg border border-dashed border-secondary p-4 text-center text-sm text-muted-foreground">
          {t("vpn.empty")}
        </div>
      ) : (
        <div className="space-y-2">
          {list.map((tunnel) => (
            <div
              key={tunnel.name}
              className="space-y-2 rounded-lg bg-background_alt p-3"
            >
              <div className="flex items-center justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex items-center gap-2 font-medium">
                    {tunnel.name}
                    <TunnelStatusBadge status={tunnel.status} />
                  </div>
                  <div className="truncate text-xs text-muted-foreground">
                    {tunnel.endpoint} → {tunnel.allowed_ips.join(", ")}
                  </div>
                  <TunnelDetails
                    status={tunnel.status}
                    cameras={camerasUsingTunnel(config, tunnel)}
                  />
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  {busy === tunnel.name ? (
                    <ActivityIndicator className="size-4" />
                  ) : (
                    <>
                      <Button
                        size="sm"
                        variant={tunnel.status?.up ? "outline" : "select"}
                        disabled={!caps?.supported && !tunnel.status?.up}
                        onClick={() =>
                          action(tunnel.name, tunnel.status?.up ? "down" : "up")
                        }
                      >
                        {tunnel.status?.up
                          ? t("vpn.disconnect")
                          : t("vpn.connect")}
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        aria-label={t("vpn.delete")}
                        onClick={() => {
                          const users = camerasUsingTunnel(config, tunnel);
                          const message = users.length
                            ? t("vpn.confirmDeleteInUse", {
                                name: tunnel.name,
                                cameras: users.join(", "),
                              })
                            : t("vpn.confirmDelete", { name: tunnel.name });
                          if (window.confirm(message)) {
                            action(tunnel.name, "delete");
                          }
                        }}
                      >
                        <LuTrash2 className="size-4 text-destructive" />
                      </Button>
                    </>
                  )}
                </div>
              </div>
              <CopyField label={t("vpn.publicKey")} value={tunnel.public_key} />
            </div>
          ))}
        </div>
      )}

      {showForm ? (
        <AddTunnelForm
          existing={list.map((tn) => tn.name)}
          onCreated={(tunnel) => {
            setShowForm(false);
            setJustCreated(tunnel);
            mutate();
            onCreated?.(tunnel);
          }}
        />
      ) : (
        <Button
          type="button"
          variant="outline"
          className="w-full"
          onClick={() => setShowForm(true)}
        >
          {t("vpn.addTunnel")}
        </Button>
      )}
    </div>
  );
}
