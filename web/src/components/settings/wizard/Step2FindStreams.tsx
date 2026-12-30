import { type ReactNode, useCallback, useEffect } from "react";
import { useTranslation } from "react-i18next";
import { LuVideo } from "react-icons/lu";
import { baseUrl } from "@/api/baseUrl";
import { CheckResult } from "@/components/config-form/theme/widgets/CheckResult";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import { useStreamSearch } from "@/hooks/use-stream-search";
import { addLogin } from "@/lib/cameraFinder";
import {
  CAMERA_BRANDS,
  type FoundStream,
  type StreamConfig,
  type StreamSearch,
  type WizardFormData,
} from "@/types/cameraWizard";
import { formatCodec } from "@/utils/codecSupport";

type Step2FindStreamsProps = {
  wizardData: Partial<WizardFormData>;
  onUpdate: (data: Partial<WizardFormData>) => void;
  onNext: () => void;
  onBack: () => void;
};

/** Finds the streams of a camera and chooses among them, so that nobody has to know how. */
export default function Step2FindStreams({
  wizardData,
  onUpdate,
  onNext,
  onBack,
}: Step2FindStreamsProps) {
  const { t } = useTranslation(["views/settings", "common"]);
  const { host, username, password, customUrl, brandTemplate } = wizardData;
  const { step, search, start } = useStreamSearch(wizardData.search);

  const look = useCallback(async () => {
    const found = await start({
      host,
      user: username,
      password,
      make: brandTemplate,
      url: customUrl && addLogin(customUrl, username, password),
    });

    if (found) {
      onUpdate(toWizardData(found));
    }
  }, [start, host, username, password, brandTemplate, customUrl, onUpdate]);

  const isNew = !wizardData.search;

  useEffect(() => {
    if (isNew) {
      void look();
    }
    // once, and again only if somebody asks for it
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const { streams, record, detect, trouble } = search;
  // trying the same once more would only bring the camera closer to locking itself
  const needsLogin =
    !step && (trouble === "login_needed" || trouble === "refused");

  return (
    <div className="flex flex-col gap-4">
      <div aria-live="polite" className="flex flex-col gap-4">
        {step ? (
          <div className="flex items-start gap-3">
            <ActivityIndicator className="mt-0.5 size-4 shrink-0" />
            <div className="text-pretty text-sm">
              <p>
                {t(`cameraWizard.step2.steps.${step}`, {
                  make: brandOf(search),
                })}
              </p>
              <p className="text-muted-foreground">
                {t("cameraWizard.step2.takesAWhile")}
              </p>
            </div>
          </div>
        ) : (
          <Verdict search={search} />
        )}
      </div>
      {record && !step && (
        <Picture key={record} url={record} alt={wizardData.cameraName ?? ""} />
      )}
      {streams.length > 0 && (
        <ul
          aria-label={t("cameraWizard.step2.list")}
          className="flex flex-col divide-y divide-secondary"
        >
          {streams.map((stream) => (
            <Row
              key={stream.url}
              stream={stream}
              isForRecording={stream.url === record}
              isForDetection={stream.url === detect}
            />
          ))}
        </ul>
      )}
      <div className="flex flex-col-reverse gap-2 pt-3 sm:flex-row sm:justify-end">
        <Button
          type="button"
          variant={needsLogin ? "select" : "default"}
          className="sm:flex-1"
          onClick={onBack}
        >
          {needsLogin
            ? t("cameraWizard.step2.enterLogin")
            : trouble
              ? t("cameraWizard.step2.change")
              : t("button.back", { ns: "common" })}
        </Button>
        {needsLogin ? null : trouble && !step ? (
          <Button
            type="button"
            variant="select"
            className="sm:flex-1"
            onClick={look}
          >
            {t("cameraWizard.step2.again")}
          </Button>
        ) : (
          <Button
            type="button"
            variant="select"
            className="sm:flex-1"
            // the choice has to be there first
            disabled={!!step || !wizardData.streams?.length}
            onClick={() => onNext()}
          >
            {t("button.continue", { ns: "common" })}
          </Button>
        )}
      </div>
    </div>
  );
}

/** What came out in the end. */
function Verdict({ search }: { search: StreamSearch }) {
  const { t } = useTranslation(["views/settings"]);
  const { streams, camera, record, detect, trouble, make } = search;
  const model = [camera?.manufacturer, camera?.model]
    .filter((one) => one && one !== "Unknown")
    .join(" ");

  if (trouble) {
    const isTapoLogin =
      make === "tplink" &&
      (trouble === "refused" || trouble === "login_needed");

    return (
      <CheckResult isGood={false}>
        {t(`cameraWizard.step2.trouble.${trouble}`)}
        {isTapoLogin && <> {t("cameraWizard.finder.tapoLogin")}</>}
      </CheckResult>
    );
  }

  return (
    <CheckResult isGood details={model}>
      {t("cameraWizard.step2.found", { count: streams.length })}{" "}
      {record !== detect
        ? t("cameraWizard.step2.chosenTwo")
        : t("cameraWizard.step2.chosenOne")}
    </CheckResult>
  );
}

type RowProps = {
  stream: FoundStream;
  isForRecording: boolean;
  isForDetection: boolean;
};

function Row({ stream, isForRecording, isForDetection }: RowProps) {
  const { t, i18n } = useTranslation(["views/settings"]);
  const { width, height, fps, video, audio } = stream;
  const details = [
    fps && t("cameraWizard.step2.fps", { fps: Math.round(fps) }),
    video && formatCodec(video),
    t(audio ? "cameraWizard.step2.withSound" : "cameraWizard.step2.noSound"),
  ].filter(Boolean);

  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-2 py-2.5 text-sm">
      <LuVideo aria-hidden className="size-5 shrink-0 text-primary-variant" />
      <div className="min-w-[min(10rem,60%)] flex-1">
        <p className="tabular-nums">
          {t("cameraWizard.step2.size", { width, height })}
        </p>
        <p className="text-xs text-muted-foreground">
          {new Intl.ListFormat(i18n.language, {
            type: "unit",
            style: "short",
          }).format(details as string[])}
        </p>
      </div>
      {(isForRecording || isForDetection) && (
        <div className="flex flex-wrap gap-1.5">
          {isForRecording && (
            <Mark>{t("cameraWizard.step2.forRecording")}</Mark>
          )}
          {isForDetection && (
            <Mark>{t("cameraWizard.step2.forDetection")}</Mark>
          )}
        </div>
      )}
    </li>
  );
}

function Mark({ children }: { children: ReactNode }) {
  return (
    <span className="whitespace-nowrap rounded-full bg-selected/15 px-2.5 py-1 text-xs text-primary">
      {children}
    </span>
  );
}

/** Shows that it's the right camera. */
function Picture({ url, alt }: { url: string; alt: string }) {
  return (
    <img
      className="max-h-[40dvh] w-full rounded-lg bg-secondary object-contain"
      src={`${baseUrl}api/ffprobe/snapshot?${new URLSearchParams({ url })}`}
      alt={alt}
      // the streams are fine without it
      onError={({ currentTarget }) => (currentTarget.hidden = true)}
    />
  );
}

function brandOf({ make }: StreamSearch): string | undefined {
  return CAMERA_BRANDS.find(({ value }) => value === make)?.label;
}

/** Get what the next steps need. */
function toWizardData(search: StreamSearch): Partial<WizardFormData> {
  const { streams, camera, make, record, detect } = search;
  const found = streams.map((stream) => ({
    url: stream.url,
    testResult: {
      success: true,
      resolution: `${stream.width}x${stream.height}`,
      videoCodec: stream.video ?? undefined,
      audioCodec: stream.audio ?? undefined,
      fps: stream.fps ?? undefined,
    },
  }));
  const chosen = found
    .filter(({ url }) => url === record || url === detect)
    // the one to record is what people look at first
    .sort((a, b) => Number(b.url === record) - Number(a.url === record));

  return {
    search,
    ...(make && { brandTemplate: make }),
    // a Reolink that offers the better way has been asked for it first
    reolinkProtocol: record?.startsWith("rtsp") ? "rtsp" : undefined,
    probeResult: camera,
    onvifPort: camera?.port,
    probeCandidates: streams.map(({ url }) => url),
    candidateTests: Object.fromEntries(
      found.map(({ url, testResult }) => [url, testResult]),
    ),
    streams: chosen.map<StreamConfig>(({ url, testResult }, index) => ({
      id: `stream_${index + 1}`,
      url,
      roles: [
        ...(url === record ? (["record"] as const) : []),
        ...(url === detect ? (["detect"] as const) : []),
      ],
      testResult,
      userTested: true,
      // that's how go2rtc gets the video of a Reolink over HTTP
      useFfmpeg: url.startsWith("http"),
    })),
  };
}
