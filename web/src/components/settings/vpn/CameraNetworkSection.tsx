import { useCallback, useState } from "react";
import useSWR from "swr";
import axios from "axios";
import { toast } from "sonner";
import { useTranslation } from "react-i18next";
import { LuCircleCheck, LuCircleX, LuTriangleAlert } from "react-icons/lu";
import { Button } from "@/components/ui/button";
import { FormLabel } from "@/components/ui/form";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { cn } from "@/lib/utils";
import VpnComposeHelp from "./VpnComposeHelp";
import { VpnCapabilities, VpnTestResult, VpnTunnel } from "@/types/vpn";
import VpnTunnelsManager, { TunnelStatusBadge } from "./VpnTunnelsManager";
import {
  apiErrorMessage,
  ensureTunnelUp,
  vpnMessage,
  vpnMessages,
} from "@/utils/vpnUtil";

type CameraNetworkSectionProps = {
  value?: string;
  onChange: (tunnel: string | undefined) => void;
  onModeChange?: (remote: boolean) => void;
  host?: string;
  testPort: number;
  /** What the port is for, shown on the test button. */
  testProtocol?: "onvif" | "stream";
};

export default function CameraNetworkSection({
  value,
  onChange,
  onModeChange,
  host,
  testPort,
  testProtocol = "stream",
}: CameraNetworkSectionProps) {
  const { t } = useTranslation(["views/settings"]);
  const [remote, setRemote] = useState<boolean>(!!value);
  const [manageOpen, setManageOpen] = useState(false);
  const [busy, setBusy] = useState<"connect" | "test" | null>(null);
  const [testResult, setTestResult] = useState<VpnTestResult | null>(null);

  const { data: caps } = useSWR<VpnCapabilities>(remote ? "vpn/status" : null);
  const { data: tunnels, mutate } = useSWR<VpnTunnel[]>(
    remote ? "vpn/tunnels" : null,
    { refreshInterval: 5000 },
  );
  const list = Array.isArray(tunnels) ? tunnels : [];
  const selected = list.find((tn) => tn.name === value);
  const selectedType = selected?.type ?? "wireguard";
  const selectedSupported = caps?.types
    ? caps.types[selectedType].supported
    : !!caps?.supported;

  const connect = useCallback(async () => {
    if (!value) return;
    setBusy("connect");
    try {
      await ensureTunnelUp(value);
      await mutate();
    } catch (err) {
      toast.error(apiErrorMessage(err, t("vpn.toast.actionFailed"), t));
    } finally {
      setBusy(null);
    }
  }, [value, mutate, t]);

  const test = useCallback(async () => {
    if (!value || !host) return;
    setBusy("test");
    setTestResult(null);
    try {
      const res = await axios.post<VpnTestResult>(`vpn/tunnels/${value}/test`, {
        host: host.trim(),
        port: testPort,
      });
      setTestResult(res.data);
    } catch (err) {
      toast.error(apiErrorMessage(err, t("vpn.toast.actionFailed"), t));
    } finally {
      setBusy(null);
    }
  }, [value, host, testPort, t]);

  return (
    <div className="space-y-3 pt-2">
      <FormLabel className="text-primary-variant">
        {t("cameraWizard.step1.network.title")}
      </FormLabel>
      <RadioGroup
        value={remote ? "vpn" : "local"}
        onValueChange={(v) => {
          const isRemote = v === "vpn";
          setRemote(isRemote);
          onModeChange?.(isRemote);
          setTestResult(null);
          if (!isRemote) onChange(undefined);
        }}
      >
        {(["local", "vpn"] as const).map((opt) => (
          <div key={opt} className="flex items-center space-x-2">
            <RadioGroupItem
              value={opt}
              id={`network-${opt}`}
              className={
                (opt === "vpn") === remote
                  ? "bg-selected from-selected/50 to-selected/90 text-selected"
                  : "bg-secondary from-secondary/50 to-secondary/90 text-secondary"
              }
            />
            <label
              htmlFor={`network-${opt}`}
              className="cursor-pointer text-sm"
            >
              {t(`cameraWizard.step1.network.${opt}`)}
            </label>
          </div>
        ))}
      </RadioGroup>

      {remote && (
        <div className="space-y-3 rounded-lg border border-secondary p-3">
          {caps && !caps.supported && (
            <div className="space-y-2 text-xs">
              <div className="flex gap-2 text-yellow-600 dark:text-yellow-400">
                <LuTriangleAlert className="mt-0.5 size-4 shrink-0" />
                <span>
                  {vpnMessages(t, caps.reasons, caps.reason_details).join(" ")}
                </span>
              </div>
              <VpnComposeHelp reasons={caps.reason_details} />
            </div>
          )}

          <div className="flex items-center gap-2">
            <Select
              value={value ?? ""}
              onValueChange={(v) => {
                onChange(v || undefined);
                setTestResult(null);
              }}
            >
              <SelectTrigger className="h-8 flex-1">
                <SelectValue
                  placeholder={
                    list.length
                      ? t("cameraWizard.step1.network.selectTunnel")
                      : t("cameraWizard.step1.network.noTunnels")
                  }
                />
              </SelectTrigger>
              <SelectContent>
                {list.map((tn) => (
                  <SelectItem key={tn.name} value={tn.name}>
                    {tn.name} · {t(`vpn.types.${tn.type ?? "wireguard"}`)} (
                    {tn.allowed_ips.join(", ")})
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => setManageOpen(true)}
            >
              {list.length
                ? t("cameraWizard.step1.network.manage")
                : t("vpn.addTunnel")}
            </Button>
          </div>

          {selected && (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <TunnelStatusBadge status={selected.status} type={selectedType} />
              <div className="flex gap-2">
                {!selected.status?.up && (
                  <Button
                    type="button"
                    size="sm"
                    variant="select"
                    disabled={busy !== null || !selectedSupported}
                    onClick={connect}
                  >
                    {busy === "connect" ? (
                      <ActivityIndicator className="size-4" />
                    ) : (
                      t("vpn.connect")
                    )}
                  </Button>
                )}
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={busy !== null || !host?.trim()}
                  onClick={test}
                >
                  {busy === "test" ? (
                    <ActivityIndicator className="size-4" />
                  ) : (
                    t(
                      testProtocol === "onvif"
                        ? "cameraWizard.step1.network.testOnvif"
                        : "cameraWizard.step1.network.testStream",
                      { port: testPort },
                    )
                  )}
                </Button>
              </div>
            </div>
          )}

          {testResult && (
            <div
              className={cn(
                "flex gap-2 text-xs",
                testResult.reachable ? "text-success" : "text-destructive",
              )}
            >
              {testResult.reachable ? (
                <LuCircleCheck className="size-4 shrink-0" />
              ) : (
                <LuCircleX className="size-4 shrink-0" />
              )}
              <span>
                {testResult.reachable
                  ? t("cameraWizard.step1.network.reachable", {
                      ms: testResult.latency_ms,
                    })
                  : t("cameraWizard.step1.network.unreachable", {
                      error: vpnMessage(
                        t,
                        testResult.error ?? "",
                        testResult.error_details,
                      ),
                    })}
              </span>
            </div>
          )}
          {testResult && testResult.via_tunnel === false && (
            <div className="flex gap-2 text-xs text-yellow-600 dark:text-yellow-400">
              <LuTriangleAlert className="size-4 shrink-0" />
              <span>{t("cameraWizard.step1.network.notInTunnel")}</span>
            </div>
          )}
          <p className="text-xs text-muted-foreground">
            {t("cameraWizard.step1.network.help")}
          </p>
        </div>
      )}

      <Dialog open={manageOpen} onOpenChange={setManageOpen}>
        <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>{t("vpn.title")}</DialogTitle>
            <DialogDescription className="sr-only">
              {t("vpn.description")}
            </DialogDescription>
          </DialogHeader>
          <VpnTunnelsManager
            onCreated={(tunnel) => {
              mutate();
              onChange(tunnel.name);
            }}
          />
        </DialogContent>
      </Dialog>
    </div>
  );
}
