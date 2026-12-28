import { Trans, useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import CopyableCode from "@/components/CopyableCode";
import {
  getDeviceName,
  getHomeAssistantLink,
  getVideoAddresses,
} from "@/lib/homeAssistant";
import type { CameraConfig, FrigateConfig } from "@/types/frigateConfig";
import OutsideLink from "./OutsideLink";

type VideoProps = { config: FrigateConfig; cameras: CameraConfig[] };

/** Where Home Assistant gets the live video, which doesn't go through the broker. */
export default function Video({ config, cameras }: VideoProps) {
  const { t, i18n } = useTranslation(["views/homeAssistant"]);
  const addresses = getVideoAddresses(
    config,
    cameras.map(({ name }) => name),
    window.location.hostname,
  );
  const nameOf = (camera: CameraConfig) => getDeviceName(camera);
  const ready = cameras.filter(({ name }) => name in addresses);
  const missing = cameras.filter(({ name }) => !(name in addresses));

  if (ready.length === 0) {
    return (
      <p className="text-pretty text-sm">
        <Trans
          ns="views/homeAssistant"
          i18nKey="video.none"
          components={{
            settings: (
              <Link
                className="underline underline-offset-2"
                to="/settings?page=systemGo2rtcStreams"
              />
            ),
          }}
        />
      </p>
    );
  }

  return (
    <div className="flex flex-col gap-4">
      <OutsideLink
        href={getHomeAssistantLink("config_flow_start", { domain: "generic" })}
      >
        {t("video.open")}
      </OutsideLink>
      <ul className="flex flex-col gap-3">
        {ready.map((camera) => (
          <li
            key={camera.name}
            className="grid items-center gap-x-4 gap-y-1.5 text-sm sm:grid-cols-[10rem_minmax(0,1fr)]"
          >
            <span className="truncate font-medium">{nameOf(camera)}</span>
            <CopyableCode
              className="min-w-0 [&_pre]:whitespace-pre-wrap [&_pre]:bg-background [&_pre]:[overflow-wrap:anywhere]"
              code={addresses[camera.name]}
              label={t("video.copyOne", { camera: nameOf(camera) })}
            />
          </li>
        ))}
      </ul>
      {missing.length > 0 && (
        <p className="text-pretty text-sm text-muted-foreground">
          {t("video.missing", {
            cameras: new Intl.ListFormat(i18n.language).format(
              missing.map(nameOf),
            ),
          })}
        </p>
      )}
    </div>
  );
}
