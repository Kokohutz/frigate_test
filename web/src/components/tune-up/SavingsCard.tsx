import { ReactNode, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { IconType } from "react-icons";
import { FaCircleCheck } from "react-icons/fa6";
import {
  LuBox,
  LuCctv,
  LuChevronDown,
  LuCircleHelp,
  LuCpu,
  LuEye,
  LuEyeOff,
  LuFilm,
  LuMoon,
  LuScanEye,
  LuShrink,
  LuTimer,
} from "react-icons/lu";
import { Link } from "react-router-dom";
import useSWR from "swr";
import { CameraNameLabel } from "@/components/camera/FriendlyNameLabel";
import { MetricsCard } from "@/components/card/MetricsCard";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import { resolveCameraName } from "@/hooks/use-camera-friendly-name";
import { useDocDomain } from "@/hooks/use-doc-domain";
import { cn } from "@/lib/utils";
import type { FrigateConfig } from "@/types/frigateConfig";
import type { Saving, ServerLoad, TuneUp } from "@/types/tuneUp";
import { formatShare, groupSavings, SavingGroup } from "@/utils/tuneUp";
import type { TuneUpActions } from "./useTuneUpActions";

const GUIDE = "/configuration/cpu_saver#tune-up";
const MODEL_SETTINGS = "/settings?page=systemDetectorsAndModel";

type SavingsCardProps = {
  tuneUp: TuneUp;
  server: ServerLoad;
  actions: TuneUpActions;
};

/** What would take load off the server, with buttons that do it. */
export default function SavingsCard({
  tuneUp,
  server,
  actions,
}: SavingsCardProps) {
  const { t } = useTranslation(["views/system"]);
  const { getLocaleDocUrl } = useDocDomain();
  const [areHiddenShown, setAreHiddenShown] = useState(false);
  const container = useRef<HTMLDivElement>(null);

  const shown = groupSavings(
    tuneUp.advice.filter(({ is_hidden }) => !is_hidden),
  );
  const hidden = tuneUp.advice.filter(({ is_hidden }) => is_hidden);
  // cameras whose costs are about to change
  const measured = new Set(
    tuneUp.changes
      .filter(({ is_pending, cost_now }) => !is_pending && cost_now === null)
      .map(({ camera }) => camera),
  );

  const groupProps = {
    server,
    measured,
    actions: {
      ...actions,
      // the button is gone by then, and the keyboard needs some place to go on from
      apply: async (savings: Saving[]) => {
        await actions.apply(savings);
        container.current?.focus({ preventScroll: true });
      },
      setHidden: async (saving: Saving, isHidden: boolean) => {
        await actions.setHidden(saving, isHidden);
        container.current?.focus({ preventScroll: true });
      },
    },
  };

  return (
    <MetricsCard
      title={t("tuneUp.savings.title")}
      description={
        shown.length > 0 ? t("tuneUp.savings.description") : undefined
      }
      action={
        <Button
          asChild
          variant="ghost"
          size="icon"
          className="-mr-1 -mt-1 size-8 shrink-0"
        >
          <a
            href={getLocaleDocUrl(GUIDE)}
            target="_blank"
            rel="noreferrer"
            aria-label={t("tuneUp.savings.guide")}
            title={t("tuneUp.savings.guide")}
          >
            <LuCircleHelp className="size-4" />
          </a>
        </Button>
      }
    >
      <div
        ref={container}
        tabIndex={-1}
        className="flex flex-col gap-6 outline-none"
      >
        {shown.length === 0 && (
          <div className="flex gap-2 text-sm">
            <FaCircleCheck
              className="mt-0.5 size-4 shrink-0 text-success"
              aria-hidden
            />
            <p className="max-w-prose text-pretty">
              {t(
                hidden.length > 0
                  ? "tuneUp.savings.emptyButHidden"
                  : "tuneUp.savings.empty",
              )}
            </p>
          </div>
        )}
        {shown.map((group, i) => (
          <Group
            key={group.kind}
            group={group}
            isFirst={i === 0}
            {...groupProps}
          />
        ))}
        {hidden.length > 0 && (
          <div>
            <Button
              variant="ghost"
              size="sm"
              className="-ml-2 gap-1.5 px-2"
              aria-expanded={areHiddenShown}
              onClick={() => setAreHiddenShown(!areHiddenShown)}
            >
              <LuChevronDown
                className={cn(
                  "size-4 transition-transform duration-200 motion-reduce:transition-none",
                  !areHiddenShown && "-rotate-90",
                )}
                aria-hidden
              />
              {t("tuneUp.savings.hidden", { count: hidden.length })}
            </Button>
            {areHiddenShown && (
              <div className="mt-3 flex flex-col gap-6">
                {groupSavings(hidden).map((group) => (
                  <Group key={group.kind} group={group} {...groupProps} />
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </MetricsCard>
  );
}

type GroupProps = {
  group: SavingGroup;
  /** Whether it's the best that can be done. */
  isFirst?: boolean;
  server: ServerLoad;
  measured: Set<string>;
  actions: TuneUpActions;
};

/** One way to save, and the cameras that it's for. */
function Group({
  group: { kind, savings },
  isFirst = false,
  server,
  measured,
  actions,
}: GroupProps) {
  const { Icon, title, text } = useExplanation(savings);
  const isBusy = savings.some(({ id }) => actions.busy.includes(id));
  const all = useActionForAll(savings, actions);

  return (
    <section className="flex gap-3" data-testid={`savings-${kind}`}>
      <Icon
        className="mt-px size-5 shrink-0 text-muted-foreground"
        aria-hidden
      />
      <div className="min-w-0 flex-1">
        <h4 className="text-sm font-medium">{title}</h4>
        <p className="mt-0.5 max-w-prose text-pretty text-sm text-muted-foreground">
          {text}
        </p>
        <ul className="mt-2 divide-y divide-border">
          {savings.map((saving) => (
            <SavingRow
              key={saving.id}
              saving={saving}
              isMain={isFirst && !all}
              server={server}
              isMeasured={measured.has(saving.camera ?? "")}
              actions={actions}
            />
          ))}
        </ul>
        {all && (
          <Button
            size="sm"
            variant={isFirst ? "select" : "default"}
            className="mt-1"
            disabled={isBusy}
            onClick={all.run}
          >
            {all.text}
          </Button>
        )}
      </div>
    </section>
  );
}

/** What can be done for several cameras at once. */
function useActionForAll(
  savings: Saving[],
  { apply, findStream }: TuneUpActions,
): { text: string; run: () => void } | undefined {
  const { t } = useTranslation(["views/system"]);
  const shown = savings.filter(({ is_hidden }) => !is_hidden);
  const unknown = shown.filter(isStreamUnknown);
  const possible = shown.filter(({ can_apply }) => can_apply);

  if (unknown.length > 1) {
    return {
      text: t("tuneUp.savings.findStreams", { count: unknown.length }),
      run: () => findStream(unknown),
    };
  }

  if (possible.length > 1) {
    return {
      text: t("tuneUp.savings.all", { count: possible.length }),
      run: () => apply(possible),
    };
  }
}

/** Whether nobody knows yet if the camera has a smaller stream. */
function isStreamUnknown({ kind, params }: Saving): boolean {
  return kind === "stream" && !params.has_looked;
}

function SavingRow({
  saving,
  isMain,
  server,
  isMeasured,
  actions,
}: {
  saving: Saving;
  /** Whether this is the best that can be done with one click. */
  isMain: boolean;
  server: ServerLoad;
  isMeasured: boolean;
  actions: TuneUpActions;
}) {
  const { t, i18n } = useTranslation(["views/system"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const detail = useDetail(saving);
  const camera = saving.camera
    ? resolveCameraName(config, saving.camera)
    : undefined;
  const isBusy = actions.busy.includes(saving.id);
  const hideText = t(
    saving.is_hidden ? "tuneUp.savings.unhide" : "tuneUp.savings.hide",
  );

  return (
    <li
      className="flex flex-wrap items-center gap-x-4 gap-y-2 py-2.5 text-sm sm:flex-nowrap"
      data-testid={`saving-${saving.id}`}
    >
      <div className="min-w-0 flex-1 basis-40">
        {saving.camera ? (
          <CameraNameLabel
            camera={saving.camera}
            className="block truncate smart-capitalize"
          />
        ) : (
          t("tuneUp.savings.allCameras")
        )}
        {detail && (
          <p className="text-xs tabular-nums text-muted-foreground">{detail}</p>
        )}
      </div>
      <span
        className={cn(
          "shrink-0 text-right tabular-nums",
          isMeasured && "text-muted-foreground",
        )}
      >
        {isMeasured
          ? t("tuneUp.measuring")
          : t("tuneUp.savings.saves", {
              share: formatShare(saving.saves / server.cores, i18n.language),
            })}
      </span>
      <div className="flex w-full shrink-0 items-center gap-1 sm:w-auto">
        <Action
          saving={saving}
          camera={camera}
          isMain={isMain}
          isBusy={isBusy}
          actions={actions}
        />
        <Button
          variant="ghost"
          size="icon"
          className="ml-auto size-9 shrink-0"
          disabled={isBusy}
          aria-label={camera ? `${hideText}: ${camera}` : hideText}
          title={hideText}
          onClick={() => actions.setHidden(saving, !saving.is_hidden)}
        >
          {saving.is_hidden ? (
            <LuEye className="size-4" />
          ) : (
            <LuEyeOff className="size-4" />
          )}
        </Button>
      </div>
    </li>
  );
}

/** Does it, or leads to where somebody can do it. */
function Action({
  saving,
  camera,
  isMain,
  isBusy,
  actions,
}: {
  saving: Saving;
  camera?: string;
  isMain: boolean;
  isBusy: boolean;
  actions: TuneUpActions;
}) {
  const { t } = useTranslation(["views/system"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const applyText = useApplyText(saving);
  const cameraPage = config?.cameras[saving.camera ?? ""]?.webui_url;

  if (saving.kind === "model") {
    return (
      <Button asChild size="sm">
        <Link to={MODEL_SETTINGS}>{t("tuneUp.savings.modelSettings")}</Link>
      </Button>
    );
  }

  if (saving.kind === "keyframes" || saving.kind === "camera_fps") {
    return cameraPage ? (
      <Button asChild size="sm">
        <a href={cameraPage} target="_blank" rel="noreferrer">
          {t("tuneUp.savings.openCamera")}
        </a>
      </Button>
    ) : null;
  }

  const isUnknown = isStreamUnknown(saving);

  if (!saving.can_apply && !isUnknown) {
    return (
      <Button asChild size="sm">
        <Link to={`/settings?page=cameraFfmpeg&camera=${saving.camera}`}>
          {t("tuneUp.savings.cameraSettings")}
        </Link>
      </Button>
    );
  }

  const text = isUnknown ? t("tuneUp.savings.findStream") : applyText;

  return (
    <Button
      size="sm"
      variant={isMain ? "select" : "default"}
      className="gap-2"
      disabled={isBusy}
      aria-label={`${text}: ${camera}`}
      onClick={() =>
        isUnknown ? actions.findStream([saving]) : actions.apply([saving])
      }
    >
      {isBusy && <ActivityIndicator className="w-auto" size={14} />}
      {text}
    </Button>
  );
}

/** What a way to save is about, in general. */
function useExplanation(savings: Saving[]): {
  Icon: IconType;
  title: string;
  text: ReactNode;
} {
  const { t } = useTranslation(["views/system"]);
  const [saving] = savings;

  switch (saving.kind) {
    case "saver":
      return {
        Icon: LuCpu,
        title: t("tuneUp.kind.saver.title"),
        text: t("tuneUp.kind.saver.text"),
      };
    case "rest":
      return {
        Icon: LuMoon,
        title: t("tuneUp.kind.rest.title"),
        text: t("tuneUp.kind.rest.text"),
      };
    case "delay":
      return {
        Icon: LuTimer,
        title: t("tuneUp.kind.delay.title"),
        text: t("tuneUp.kind.delay.text"),
      };
    case "keyframes":
      return {
        Icon: LuFilm,
        title: t("tuneUp.kind.keyframes.title"),
        text: t("tuneUp.kind.keyframes.text"),
      };
    case "stream": {
      const isCoarser = savings.some(
        ({ kind, params }) =>
          kind === "stream" &&
          params.new_width !== undefined &&
          params.new_width < params.detect_width,
      );
      return {
        Icon: LuShrink,
        title: t("tuneUp.kind.stream.title"),
        text: isCoarser
          ? `${t("tuneUp.kind.stream.text")} ${t("tuneUp.kind.stream.coarser")}`
          : t("tuneUp.kind.stream.text"),
      };
    }
    case "detect_fps":
      return {
        Icon: LuScanEye,
        title: t("tuneUp.kind.detectFps.title"),
        text: t("tuneUp.kind.detectFps.text", { fps: saving.params.new_fps }),
      };
    case "camera_fps": {
      const isRecorded = savings.some(
        ({ kind, params }) => kind === "camera_fps" && params.is_recorded,
      );
      return {
        Icon: LuCctv,
        title: t("tuneUp.kind.cameraFps.title"),
        text: isRecorded
          ? `${t("tuneUp.kind.cameraFps.text")} ${t("tuneUp.kind.cameraFps.recorded")}`
          : t("tuneUp.kind.cameraFps.text"),
      };
    }
    case "model":
      return {
        Icon: LuBox,
        title: t("tuneUp.kind.model.title"),
        text: t("tuneUp.kind.model.text"),
      };
  }
}

/** What there is to say about a single camera. */
function useDetail(saving: Saving): string | undefined {
  const { t, i18n } = useTranslation(["views/system"]);
  const format = (seconds: number) =>
    seconds.toLocaleString(i18n.language, { maximumFractionDigits: 1 });

  switch (saving.kind) {
    case "delay": {
      const { interval, delay } = saving.params;
      return t("tuneUp.kind.delay.detail", {
        interval: format(interval),
        delay: format(delay),
      });
    }
    case "keyframes": {
      const { interval, fps } = saving.params;
      return t("tuneUp.kind.keyframes.detail", {
        interval: format(interval),
        fps,
      });
    }
    case "stream": {
      const { width, height, new_width, new_height, has_looked } =
        saving.params;
      const size =
        width && height
          ? `${width}×${height}`
          : t("tuneUp.kind.stream.unknown");

      return new_width && new_height
        ? `${size} → ${new_width}×${new_height}`
        : has_looked
          ? t("tuneUp.kind.stream.none", { size })
          : size;
    }
    case "detect_fps":
      return t("tuneUp.kind.detectFps.detail", { fps: saving.params.fps });
    case "camera_fps":
      return t("tuneUp.kind.cameraFps.detail", {
        fps: saving.params.fps,
        newFps: saving.params.new_fps,
      });
  }
}

/** What the button says that does it. */
function useApplyText(saving: Saving): string | undefined {
  const { t, i18n } = useTranslation(["views/system"]);

  switch (saving.kind) {
    case "saver":
      return t("tuneUp.kind.saver.apply");
    case "rest":
      return t("tuneUp.kind.rest.apply");
    case "delay":
      return t("tuneUp.kind.delay.apply", {
        delay: saving.params.new_delay.toLocaleString(i18n.language),
      });
    case "stream":
      return t("tuneUp.kind.stream.apply");
    case "detect_fps":
      return t("tuneUp.kind.detectFps.apply", { fps: saving.params.new_fps });
  }
}
