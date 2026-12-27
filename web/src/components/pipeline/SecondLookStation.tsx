import { useTranslation } from "react-i18next";
import { LuCloud, LuHistory, LuMonitorSmartphone } from "react-icons/lu";
import type { IconType } from "react-icons";
import { Skeleton } from "@/components/ui/skeleton";
import { useModal } from "@/hooks/use-modal";
import { useTimeText } from "@/hooks/use-time-text";
import type { SecondLookProgress } from "@/types/stats";
import { countLeft } from "@/utils/detectionUtil";
import Station, { Fact, TextLink, Trouble } from "./Station";

const DETECTION = "/system#detection";
const SETTINGS = "/settings?page=systemSecondLook";

type SecondLookStationProps = {
  progress?: SecondLookProgress;
  /** How many devices are checking recordings right now. */
  helpers: number;
  hasFailed: boolean;
};

/** Who goes over the recordings again, and what that has brought. */
export default function SecondLookStation({
  progress,
  helpers,
  hasFailed,
}: SecondLookStationProps) {
  const { t, i18n } = useTranslation(["views/pipeline", "views/system"]);

  return (
    <Station
      area="secondLook"
      icon={LuHistory}
      title={t("secondLook.title")}
      to={DETECTION}
      settings={{ to: SETTINGS, text: t("secondLook.settings") }}
    >
      {!progress ? (
        hasFailed ? (
          <Trouble>{t("failed")}</Trouble>
        ) : (
          <Skeleton className="h-32 w-full rounded-lg" />
        )
      ) : !progress.enabled ? (
        <p className="text-pretty text-muted-foreground">
          {t("detection.secondLook.disabled", { ns: "views/system" })}{" "}
          <TextLink to={SETTINGS} text={t("secondLook.turnOn")} />
        </p>
      ) : (
        <>
          <Fact
            value={progress.total_found.toLocaleString(i18n.language)}
            unit={t("secondLook.found", { count: progress.total_found })}
          />
          <Coverage progress={progress} />
          <Workers progress={progress} helpers={helpers} />
        </>
      )}
    </Station>
  );
}

function Coverage({ progress }: { progress: SecondLookProgress }) {
  const { t, i18n } = useTranslation(["views/system"]);
  const total = Object.values(progress.cameras).reduce(
    (sum, { total }) => sum + total,
    0,
  );
  const done = total - countLeft(progress);

  if (total === 0) {
    return (
      <p className="text-pretty text-muted-foreground">
        {t("detection.secondLook.nothing")}
      </p>
    );
  }

  return (
    <div className="flex flex-col gap-1.5">
      <div
        aria-hidden
        className="h-2 overflow-hidden rounded-full bg-secondary"
      >
        <div
          className="h-full rounded-full bg-[#257de0] transition-[width] duration-500 dark:bg-[#338ced]"
          style={{ width: `${(done / total) * 100}%` }}
        />
      </div>
      <p className="text-pretty text-xs tabular-nums text-muted-foreground">
        {done.toLocaleString(i18n.language)}{" "}
        {t("detection.secondLook.checked", {
          count: total,
          total: total.toLocaleString(i18n.language),
        })}
      </p>
    </div>
  );
}

type WorkersProps = {
  progress: SecondLookProgress;
  helpers: number;
};

function Workers({ progress, helpers }: WorkersProps) {
  const { t } = useTranslation(["views/pipeline"]);
  const timeText = useTimeText();
  const { run, is_ready, enabled, next_start } = progress.kaggle;
  const isKaggleOn = enabled && is_ready;
  const { data: modal } = useModal();
  const isModalReady =
    modal?.accounts.some((account) => account.enabled && account.is_ready) ??
    false;

  return (
    <ul className="flex flex-col gap-2">
      {helpers > 0 && (
        <Worker
          icon={LuMonitorSmartphone}
          text={t("secondLook.devices", { count: helpers })}
        />
      )}
      {modal?.batch ? (
        <Worker icon={LuCloud} text={t("secondLook.modal")} />
      ) : (
        isModalReady &&
        modal?.next_batch && (
          <Worker
            icon={LuCloud}
            text={t("secondLook.modalNext", {
              time: timeText(modal.next_batch, "moment"),
            })}
          />
        )
      )}
      {run ? (
        <Worker icon={LuCloud} text={t("secondLook.kaggle")} />
      ) : (
        isKaggleOn &&
        next_start !== null && (
          <Worker
            icon={LuCloud}
            text={t("secondLook.kaggleNext", {
              time: timeText(next_start, "moment"),
            })}
          />
        )
      )}
      {helpers === 0 && !run && !modal?.batch && countLeft(progress) > 0 && (
        <li className="text-pretty text-muted-foreground">
          {t("secondLook.nobody")}{" "}
          <TextLink to={DETECTION} text={t("secondLook.start")} />
        </li>
      )}
    </ul>
  );
}

function Worker({ icon: Icon, text }: { icon: IconType; text: string }) {
  return (
    <li className="flex items-start gap-2.5">
      <Icon
        aria-hidden
        className="mt-0.5 size-4 shrink-0 text-muted-foreground"
      />
      <span className="min-w-0 text-pretty">{text}</span>
    </li>
  );
}
