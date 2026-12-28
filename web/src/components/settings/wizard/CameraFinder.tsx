import { type KeyboardEvent, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuCctv, LuSearch } from "react-icons/lu";
import useSWR from "swr";
import { toast } from "sonner";
import { CheckResult } from "@/components/config-form/theme/widgets/CheckResult";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { resolveCameraName } from "@/hooks/use-camera-friendly-name";
import { useFoundCameras } from "@/hooks/use-found-cameras";
import { isClosed } from "@/lib/cameraFinder";
import type { FoundCamera } from "@/types/cameraFinder";
import { CAMERA_BRANDS } from "@/types/cameraWizard";
import type { FrigateConfig } from "@/types/frigateConfig";
import { getErrorMessage } from "@/utils/errorUtil";
import { ensureTunnelUp } from "@/utils/vpnUtil";

type CameraFinderProps = {
  /** The IP address that's filled in. */
  chosen?: string;
  /** Look behind this VPN tunnel. */
  tunnel?: string;
  onChoose: (camera: FoundCamera) => void;
};

/** Looks for cameras, as hardly anybody knows their addresses by heart. */
export default function CameraFinder({
  chosen,
  tunnel,
  onChoose,
}: CameraFinderProps) {
  const { t, i18n } = useTranslation(["views/settings", "common"]);
  const { found, look } = useFoundCameras(tunnel);
  const [isBusy, setIsBusy] = useState(false);
  const [isElsewhere, setIsElsewhere] = useState(false);

  const start = async (network?: string) => {
    setIsBusy(true);

    try {
      if (tunnel) {
        await ensureTunnelUp(tunnel);
      }

      await look(network);
    } catch (error) {
      toast.error(
        t("cameraWizard.finder.failed", { error: getErrorMessage(error) }),
        { position: "top-center" },
      );
    } finally {
      setIsBusy(false);
    }
  };

  const camera = found?.cameras.find(({ host }) => host === chosen);
  const networks = new Intl.ListFormat(i18n.language).format(
    found?.networks ?? [],
  );

  return (
    <div className="flex flex-col gap-3 rounded-lg border border-secondary p-3">
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <p className="min-w-[min(12rem,100%)] flex-1 text-pretty text-sm">
          {tunnel
            ? t("cameraWizard.finder.introTunnel", { tunnel })
            : t("cameraWizard.finder.intro")}
        </p>
        <Button
          type="button"
          size="sm"
          variant={found ? "outline" : "select"}
          className="gap-2"
          disabled={isBusy}
          onClick={() => start()}
        >
          {isBusy ? (
            <ActivityIndicator className="size-4" />
          ) : (
            <LuSearch aria-hidden className="size-4" />
          )}
          {t(
            isBusy
              ? "cameraWizard.finder.looking"
              : found
                ? "cameraWizard.finder.again"
                : "cameraWizard.finder.look",
          )}
        </Button>
      </div>
      <div role="status" className="flex flex-col gap-3 empty:hidden">
        {found && !isBusy && found.cameras.length === 0 && (
          <CheckResult isGood={false}>
            {networks
              ? t("cameraWizard.finder.nothing", { networks })
              : t("cameraWizard.finder.nowhere")}
          </CheckResult>
        )}
        {found && found.cameras.length > 0 && (
          <ul
            aria-label={t("cameraWizard.finder.list")}
            className="scrollbar-container -m-1 flex max-h-72 flex-col gap-1.5 overflow-y-auto p-1"
          >
            {found.cameras.map((camera) => (
              <Row
                key={camera.host}
                camera={camera}
                isChosen={camera.host === chosen}
                onChoose={() => onChoose(camera)}
              />
            ))}
          </ul>
        )}
        {camera && isClosed(camera) && (
          <CheckResult isGood={false}>
            {camera.make === "tplink"
              ? t("cameraWizard.finder.tapoClosed")
              : t("cameraWizard.finder.closed")}
          </CheckResult>
        )}
        {camera?.make === "tplink" && !isClosed(camera) && (
          <p className="text-pretty text-xs text-primary-variant">
            {t("cameraWizard.finder.tapoLogin")}
          </p>
        )}
      </div>
      {found &&
        !isBusy &&
        (isElsewhere || found.networks.length === 0 ? (
          <Elsewhere onLook={start} />
        ) : (
          <p className="text-xs text-muted-foreground">
            {found.cameras.length > 0 && (
              <>{t("cameraWizard.finder.looked", { networks })} </>
            )}
            <button
              type="button"
              className="rounded-sm underline underline-offset-2 hover:text-primary"
              onClick={() => setIsElsewhere(true)}
            >
              {t("cameraWizard.finder.elsewhere")}
            </button>
          </p>
        ))}
    </div>
  );
}

type RowProps = {
  camera: FoundCamera;
  isChosen: boolean;
  onChoose: () => void;
};

function Row({ camera, isChosen, onChoose }: RowProps) {
  const { t, i18n } = useTranslation(["views/settings"]);
  const { data: config } = useSWR<FrigateConfig>("config");
  const { host, name, model, make, added } = camera;
  const brand = CAMERA_BRANDS.find(({ value }) => value === make)?.label;
  const title = name ?? model ?? brand ?? t("cameraWizard.finder.unnamed");
  // Tells more than what's in the title already. Some brands are several makes in one
  const details = [model, brand].find(
    (one) =>
      one &&
      !one
        .split(/[/,()]/)
        .some(
          (part) =>
            part.trim() &&
            title.toLowerCase().includes(part.trim().toLowerCase()),
        ),
  );

  return (
    <li>
      <button
        type="button"
        aria-pressed={isChosen}
        className="flex w-full items-center gap-3 rounded-md border border-transparent bg-secondary px-3 py-2 text-start text-sm transition-colors aria-pressed:border-selected aria-pressed:bg-selected/15 aria-[pressed=false]:hover:border-secondary-highlight aria-[pressed=false]:hover:bg-secondary-highlight"
        onClick={onChoose}
      >
        <LuCctv aria-hidden className="size-5 shrink-0 text-primary-variant" />
        <span className="min-w-0 flex-1">
          <span className="block [overflow-wrap:anywhere]">{title}</span>
          <span className="block text-xs text-muted-foreground [overflow-wrap:anywhere]">
            {details ? `${host} · ${details}` : host}
          </span>
          {added.length > 0 && (
            <span className="block text-xs text-muted-foreground [overflow-wrap:anywhere]">
              {t("cameraWizard.finder.added", {
                cameras: new Intl.ListFormat(i18n.language).format(
                  added.map((name) => resolveCameraName(config, name)),
                ),
              })}
            </span>
          )}
        </span>
      </button>
    </li>
  );
}

function Elsewhere({ onLook }: { onLook: (network: string) => void }) {
  const { t } = useTranslation(["views/settings"]);
  const id = useId();
  const [network, setNetwork] = useState("");
  const isValid = /^\d{1,3}(\.\d{1,3}){3}(\/\d{1,2})?$/.test(network.trim());

  const look = () => {
    if (isValid) {
      onLook(network.trim());
    }
  };

  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id}>{t("cameraWizard.finder.network")}</Label>
      <div className="flex gap-2">
        <Input
          id={id}
          className="h-8 min-w-0 flex-1"
          inputMode="decimal"
          autoComplete="off"
          placeholder="192.168.20.1"
          value={network}
          onChange={({ target }) => setNetwork(target.value)}
          onKeyDown={(event: KeyboardEvent) => {
            // it's inside of another form
            if (event.key === "Enter") {
              event.preventDefault();
              look();
            }
          }}
        />
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={!isValid}
          onClick={look}
        >
          {t("cameraWizard.finder.lookThere")}
        </Button>
      </div>
      <p className="text-pretty text-xs text-muted-foreground">
        {t("cameraWizard.finder.networkHelp")}
      </p>
    </div>
  );
}
