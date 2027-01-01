import type { ReactNode } from "react";
import { isDesktop } from "react-device-detect";
import { useTranslation } from "react-i18next";
import type { IconType } from "react-icons";
import { LuMic, LuMicOff, LuMonitorSmartphone, LuMoon } from "react-icons/lu";
import { Link } from "react-router-dom";
import useSWR from "swr";
import HelpObstacle from "@/components/detection/HelpObstacle";
import TellMe from "@/components/messages/TellMe";
import { Skeleton } from "@/components/ui/skeleton";
import { resolveCameraName } from "@/hooks/use-camera-friendly-name";
import { useDocDomain } from "@/hooks/use-doc-domain";
import { useHelpObstacle } from "@/hooks/use-help-obstacle";
import { PAGE_ID } from "@/lib/browser-detection/serverLink";
import { makeRule, soundsOf } from "@/lib/messages/rules";
import { isAlarm } from "@/lib/sounds";
import type { FrigateConfig } from "@/types/frigateConfig";
import type { SoundsState } from "@/types/sounds";
import { isReplayCamera } from "@/utils/cameraUtil";
import { capitalizeAll, formatList } from "@/utils/stringUtil";
import type { SectionRendererProps } from "./registry";

const REFRESH_INTERVAL = 10_000;

/** More names than this are too many to read. */
const MOST_NAMES = 3;

const LINK =
  "rounded-sm text-primary underline underline-offset-4 outline-none focus-visible:ring-2 focus-visible:ring-selected";

/** Which cameras send sound at all, and who listens to it. */
export default function SoundListeners({ formContext }: SectionRendererProps) {
  const { data: state, error } = useSWR<SoundsState>("sounds", {
    refreshInterval: REFRESH_INTERVAL,
  });
  const config = formContext?.fullConfig;
  const camera = formContext?.cameraName;

  if (!config || !formContext.formData?.enabled || (error && !state)) {
    return null;
  }

  if (!state) {
    return (
      <div className="flex max-w-prose flex-col gap-3">
        <Skeleton className="h-5 w-4/5" />
        {!camera && <Skeleton className="h-5 w-3/5" />}
        {!camera && <Skeleton className="h-10 w-full" />}
      </div>
    );
  }

  const cameras = Object.values(config.cameras).filter(({ name, enabled }) =>
    camera ? name === camera : enabled,
  );
  const alarms = soundsOf(cameras).filter(isAlarm);

  return (
    <div className="flex max-w-prose flex-col items-start gap-3">
      <ul className="flex w-full flex-col gap-3 text-sm tabular-nums text-primary-variant">
        {camera ? (
          <Microphone hasSound={state.microphones[camera] ?? null} />
        ) : (
          <>
            <Microphones config={config} microphones={state.microphones} />
            <Listeners state={state} config={config} />
          </>
        )}
      </ul>
      {alarms.length > 0 && (
        <TellMe
          about="alarm"
          className="-ml-3 gap-3"
          rule={makeRule({ sounds: alarms, cameras: camera ? [camera] : [] })}
        />
      )}
    </div>
  );
}

/** Whether a camera sends sound. */
function Microphone({ hasSound }: { hasSound: boolean | null }) {
  const { t } = useTranslation(["views/settings"]);

  if (hasSound === false) {
    return (
      <Line icon={LuMicOff}>
        {t("sounds.microphones.silent")} <SilenceLink />
      </Line>
    );
  }

  return (
    <Line icon={LuMic}>
      {t(hasSound ? "sounds.microphones.camera" : "sounds.microphones.unknown")}
    </Line>
  );
}

type MicrophonesProps = {
  config: FrigateConfig;
  microphones: SoundsState["microphones"];
};

/** How many cameras send sound, and which ones don't. */
function Microphones({ config, microphones }: MicrophonesProps) {
  const { t } = useTranslation(["views/settings"]);
  const known = Object.values(config.cameras)
    .filter(({ name, enabled }) => enabled && !isReplayCamera(name))
    .map((camera) => ({ camera, hasSound: microphones[camera.name] ?? null }))
    .filter(({ hasSound }) => hasSound !== null);
  const silent = known.filter(({ hasSound }) => !hasSound);
  const count = known.length;

  if (count === 0) {
    return <Line icon={LuMic}>{t("sounds.microphones.noneKnown")}</Line>;
  }

  if (silent.length === 0) {
    return <Line icon={LuMic}>{t("sounds.microphones.all", { count })}</Line>;
  }

  if (silent.length === count) {
    return (
      <Line icon={LuMicOff}>
        {t("sounds.microphones.none", { count })} <SilenceLink />
      </Line>
    );
  }

  return (
    <Line icon={LuMic}>
      {t("sounds.microphones.some", { heard: count - silent.length, count })}{" "}
      {silent.length <= MOST_NAMES &&
        t("sounds.microphones.without", {
          cameras: formatList(
            silent.map(({ camera }) =>
              capitalizeAll(resolveCameraName(config, camera)),
            ),
          ),
        })}{" "}
      <SilenceLink />
    </Line>
  );
}

function SilenceLink() {
  const { t } = useTranslation(["views/settings"]);
  const { getLocaleDocUrl } = useDocDomain();

  return (
    <a
      className={LINK}
      href={getLocaleDocUrl("usage/sounds#not-heard")}
      target="_blank"
      rel="noreferrer"
    >
      {t("sounds.microphones.help")}
    </a>
  );
}

type ListenersProps = { state: SoundsState; config: FrigateConfig };

/** Who listens at the moment, and what happens when nobody has the app open. */
function Listeners({ state, config }: ListenersProps) {
  const { t, i18n } = useTranslation(["views/settings"]);
  const { obstacle, letHelp } = useHelpObstacle();

  if (!state.enabled) {
    return null;
  }

  if (!state.available) {
    return (
      <Line icon={LuMonitorSmartphone}>{t("sounds.listeners.noModel")}</Line>
    );
  }

  const isModalListening =
    config.modal?.enabled && config.modal.sounds && !config.local_mode;
  const others = state.active.filter((page) => page !== PAGE_ID).length;
  const names = [
    // phones only listen where somebody watches
    !obstacle && isDesktop && t("sounds.listeners.device"),
    others > 0 && t("sounds.listeners.others", { count: others }),
    state.lent > 0 && t("sounds.listeners.modal"),
  ].filter((name) => name !== false);
  const list = new Intl.ListFormat(i18n.language, { type: "conjunction" });

  return (
    <>
      <Line icon={LuMonitorSmartphone}>
        {names.length > 0
          ? t("sounds.listeners.now", { names: list.format(names) })
          : !obstacle && t("sounds.listeners.phone")}
        {names.length === 0 && obstacle && (
          <HelpObstacle obstacle={obstacle} letHelp={letHelp} />
        )}{" "}
        {state.waiting > 0 &&
          t("sounds.listeners.waiting", { count: state.waiting })}
      </Line>
      <Line icon={LuMoon}>
        {isModalListening ? t("sounds.away.modal") : t("sounds.away.nobody")}{" "}
        {!isModalListening && !config.local_mode && (
          <Link className={LINK} to="/settings?page=systemModal">
            {t("sounds.away.useModal")}
          </Link>
        )}
      </Line>
    </>
  );
}

function Line({
  icon: Icon,
  children,
}: {
  icon: IconType;
  children: ReactNode;
}) {
  return (
    <li className="flex items-start gap-3">
      <Icon
        className="mt-0.5 size-4 shrink-0 text-muted-foreground"
        aria-hidden
      />
      <div className="min-w-0 flex-1 text-pretty">{children}</div>
    </li>
  );
}
