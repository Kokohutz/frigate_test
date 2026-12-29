import { type ReactNode, useCallback, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuTriangleAlert } from "react-icons/lu";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import { useRestart } from "@/api/ws";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import DocLink from "@/components/who-detects/DocLink";
import MoreSettings from "@/components/who-detects/MoreSettings";
import RestartDialog from "@/components/overlay/dialog/RestartDialog";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import SourceRow, { type RowState } from "@/components/who-detects/SourceRow";
import TestPicture from "@/components/who-detects/TestPicture";
import { useDeviceName } from "@/hooks/use-device-name";
import { useSorting } from "@/hooks/use-sorting";
import { isOver, useWhoDetects } from "@/hooks/use-who-detects";
import { resolveCameraName } from "@/hooks/use-camera-friendly-name";
import type { Detection } from "@/lib/browser-detection/boxes";
import { showGpuHelp } from "@/lib/gpu/help";
import { makePlan, moveTo, type Source, SOURCES } from "@/lib/who-detects/plan";
import {
  camerasKeepingNothing,
  hasBatches,
  hasOtherModels,
} from "@/lib/who-detects/checks";
import {
  peopleFound,
  serverLoad,
  type ServerTrial,
  toDetections,
} from "@/lib/who-detects/results";
import type { SettingsPageProps } from "./SingleSectionPage";

type Row = {
  state: RowState;
  about: string;
  result: ReactNode;
  actions: ReactNode;
  /** Null as long as it hasn't looked at the picture. */
  found: Detection[] | null;
};

/** Who finds the objects, in which order, and whether they can do it. */
const PAGE =
  "scrollbar-container size-full overflow-y-auto pb-6 pl-1 pr-3 [container-type:inline-size]";

export default function WhoDetectsView(page: SettingsPageProps) {
  const { t, i18n } = useTranslation(["views/whoDetects", "views/settings"]);
  const getDeviceName = useDeviceName();
  const { send: sendRestart } = useRestart();
  const [isRestartOpen, setIsRestartOpen] = useState(false);
  const [shown, setShown] = useState<Source | null>(null);

  const {
    config,
    who,
    modal,
    hasFailed,
    reload,
    order,
    on,
    device,
    test,
    turn,
    move,
    save,
  } = useWhoDetects(
    useCallback(
      (undo: () => void) =>
        toast.success(t("toast.saved"), {
          action: { label: t("action.undo"), onClick: undo },
        }),
      [t],
    ),
    useCallback(
      (message: string) => toast.error(t("toast.failed", { message })),
      [t],
    ),
  );
  const { list, heldIndex, targetIndex, handleOf, offsetOf } = useSorting(
    (from, to) => void move(moveTo(order, order[from], to)),
  );

  // that works even if nobody knows who can detect right now
  const more = config && (
    <div className="mt-10 max-w-5xl">
      <MoreSettings config={config} page={page} save={save} />
    </div>
  );

  if (hasFailed) {
    return (
      <div className={PAGE}>
        <div role="alert" className="flex flex-col items-start gap-3 text-sm">
          <p>{t("loadFailed")}</p>
          <Button size="sm" onClick={() => void reload()}>
            {t("retry")}
          </Button>
          <DocLink path="configuration/browser_detection" />
        </div>
        {more}
      </div>
    );
  }

  if (!config || !who) {
    return (
      <div className="flex justify-center py-16">
        <ActivityIndicator />
      </div>
    );
  }

  const start = (source: Source) => {
    setShown(source);
    void test(source);
  };

  const money = (dollars: number, digits = 2) =>
    dollars.toLocaleString(i18n.language, {
      style: "currency",
      currency: "USD",
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    });

  /** How somebody did, for both that find something. */
  const tell = (found: Detection[], took: number) => {
    const count = peopleFound(who.people, found).filter(Boolean).length;
    const key = count === who.people.length ? "all" : count ? "some" : "none";
    return {
      state: (key === "all" ? "good" : "poor") as RowState,
      text: t(`result.${key}`, {
        time: took.toLocaleString(i18n.language, {
          maximumFractionDigits: took < 10 ? 1 : 0,
        }),
      }),
    };
  };

  const describeTrial = (
    trial: ServerTrial | null,
    startingText: string,
  ): Pick<Row, "state" | "result" | "found"> => {
    if (!trial) {
      return { state: "untested", result: null, found: null };
    }

    if (!isOver(trial)) {
      return {
        state: "running",
        result: (
          <p>
            {trial.state === "starting"
              ? startingText
              : t(`progress.${trial.state}`)}
          </p>
        ),
        found: null,
      };
    }

    if (trial.state === "failed" || trial.took === null) {
      return {
        state: "bad",
        result: (
          <>
            <p>{t(`problem.${trial.problem ?? "failed"}`)}</p>
            {trial.message && (
              <p className="text-xs text-muted-foreground [overflow-wrap:anywhere]">
                {trial.message}
              </p>
            )}
          </>
        ),
        found: null,
      };
    }

    const found = toDetections(trial);
    const { state, text } = tell(found, trial.took);
    return { state, result: <p>{text}</p>, found };
  };

  const testButton = (source: Source, state: RowState) => (
    <Button
      size="sm"
      disabled={state === "running"}
      onClick={() => start(source)}
    >
      {t(state === "untested" ? "action.test" : "action.testAgain")}
    </Button>
  );

  const turnButton = (source: Source, text?: string) => (
    <Button
      size="sm"
      variant={on[source] || source === "server" ? "default" : "select"}
      onClick={() => {
        if (!on[source]) {
          setShown(source);
        }

        void turn(source, !on[source]);
      }}
    >
      {text ?? t(on[source] ? "action.turnOff" : "action.turnOnAndTest")}
    </Button>
  );

  const describeDevice = (): Row => {
    const about = t("about.device");

    if (!on.device) {
      const showsBoxes = config.browser_detection?.enabled;
      return {
        about,
        state: "off",
        result: showsBoxes ? <p>{t("showsOnly")}</p> : null,
        actions: showsBoxes ? (
          <>
            {turnButton("device", t("action.saveToo"))}
            <Button
              size="sm"
              onClick={() =>
                void save({ browser_detection: { enabled: false } })
              }
            >
              {t("action.turnOff")}
            </Button>
          </>
        ) : (
          turnButton("device")
        ),
        found: null,
      };
    }

    let row: Pick<Row, "state" | "result" | "found"> = {
      state: "untested",
      result: null,
      found: null,
    };
    let trouble = null;

    if (device?.status === "running") {
      row = {
        state: "running",
        result: <p>{t("progress.device")}</p>,
        found: null,
      };
    } else if (device?.status === "failed") {
      row = { state: "bad", result: <p>{t("problem.device")}</p>, found: null };
    } else if (device?.status === "done") {
      const { trial } = device;
      const { state, text } = tell(trial.found, trial.took);
      trouble = trial.gpuTrouble;
      row = {
        state,
        found: trial.found,
        result: (
          <p>
            {text}
            {trial.device && (
              <> {t("result.with", { device: getDeviceName(trial.device) })}</>
            )}
          </p>
        ),
      };
    }

    return {
      ...row,
      about,
      actions: (
        <>
          {testButton("device", row.state)}
          {trouble && (
            <Button size="sm" onClick={() => showGpuHelp(trouble)}>
              {t("action.whyNotGpu")}
            </Button>
          )}
          {turnButton("device")}
        </>
      ),
    };
  };

  const describeModal = (): Row => {
    const ready =
      modal?.accounts.filter(({ is_ready, enabled }) => is_ready && enabled) ??
      [];
    const limit = ready.reduce((sum, { limit }) => sum + limit, 0);
    const spent = ready.reduce((sum, { spent }) => sum + spent, 0);
    const about = ready.length
      ? t("about.modalAccounts", {
          count: ready.length,
          limit: money(limit, 0),
        })
      : t("about.modal");

    if (config.local_mode) {
      return {
        about,
        state: "off",
        result: <p>{t("problem.blocked")}</p>,
        actions: null,
        found: null,
      };
    }

    if (modal && !ready.length) {
      return {
        about,
        state: "off",
        result: <p>{t("noAccount")}</p>,
        actions: (
          <Button size="sm" variant="select" asChild>
            <Link to="/settings?page=systemModal">{t("action.setUp")}</Link>
          </Button>
        ),
        found: null,
      };
    }

    const budget = limit > 0 && (
      <div className="flex max-w-sm flex-col gap-1 pt-1">
        <Progress
          value={Math.min(100, (spent / limit) * 100)}
          aria-hidden
          className="h-1.5"
        />
        <p className="tabular-nums text-muted-foreground">
          {t("used", { spent: money(spent), limit: money(limit, 0) })}
        </p>
      </div>
    );

    if (!on.modal) {
      return {
        about,
        state: "off",
        result: budget || null,
        actions: turnButton("modal"),
        found: null,
      };
    }

    const row = describeTrial(who.modal.trial, t("progress.wakes"));
    return {
      ...row,
      about,
      result: (
        <>
          {row.result}
          {budget}
        </>
      ),
      actions: (
        <>
          {testButton("modal", row.state)}
          {turnButton("modal")}
        </>
      ),
    };
  };

  const describeServer = (): Row => {
    const { cores, missing, trial, is_on, will_be_on } = who.server;
    const row = describeTrial(trial, t("progress.loads"));
    const load = trial?.state === "done" ? serverLoad(trial, cores) : null;
    const isDone = row.state === "good" || row.state === "poor";
    const state =
      row.state !== "running" && !on.server
        ? "off"
        : isDone && load?.isTooMuch
          ? "poor"
          : row.state;

    return {
      state,
      about: t(missing.includes("avx") ? "about.serverNoAvx" : "about.server", {
        count: cores,
      }),
      found: row.found,
      result: (
        <>
          {row.result}
          {load && (
            <p>
              {t(load.isTooMuch ? "result.tooMuch" : "result.load", {
                percent: load.share.toLocaleString(i18n.language, {
                  style: "percent",
                  maximumFractionDigits: 0,
                }),
              })}
            </p>
          )}
          {is_on !== will_be_on && (
            <p>{t(will_be_on ? "restart.on" : "restart.off")}</p>
          )}
          {!on.server && hasOtherModels(config) && (
            <p>
              {t("configMessages.browserDetection.otherModels", {
                ns: "views/settings",
              })}
            </p>
          )}
        </>
      ),
      actions: (
        <>
          {testButton("server", row.state)}
          {is_on !== will_be_on && (
            <Button
              size="sm"
              variant="select"
              onClick={() => setIsRestartOpen(true)}
            >
              {t("restart.button")}
            </Button>
          )}
          {turnButton("server", on.server ? undefined : t("action.turnOn"))}
        </>
      ),
    };
  };

  const rows: Record<Source, Row> = {
    device: describeDevice(),
    modal: describeModal(),
    server: describeServer(),
  };
  const seen =
    shown && rows[shown].found
      ? shown
      : (order.find((source) => rows[source].found) ?? null);

  const testable = order.filter(
    (source) => on[source] && !["off", "running"].includes(rows[source].state),
  );
  const works = Object.fromEntries(
    SOURCES.map((source) => [
      source,
      on[source] &&
        rows[source].state !== "bad" &&
        rows[source].state !== "off",
    ]),
  ) as Record<Source, boolean>;
  const plan = makePlan({
    // while a row is dragged, it already tells what that would change
    order:
      heldIndex !== null && targetIndex !== null
        ? moveTo(order, order[heldIndex], targetIndex)
        : order,
    works,
    modal: {
      live: config.modal?.live ?? false,
      unwatched: config.modal?.unwatched ?? false,
      batches: hasBatches(config),
    },
    devicesLookBack: config.second_look?.enabled ?? false,
  });

  // whoever looks later needs something to look at
  const lost = ["later", "batches"].includes(plan.unwatched)
    ? camerasKeepingNothing(config).map(({ name }) =>
        resolveCameraName(config, name),
      )
    : [];

  return (
    <div className={PAGE}>
      <div className="grid max-w-5xl gap-x-10 gap-y-8 [@container_(min-width:760px)]:grid-cols-[minmax(0,1fr)_20rem]">
        <section className="flex min-w-0 flex-col gap-3">
          <div className="flex flex-wrap items-end justify-between gap-x-4 gap-y-2">
            <div>
              <h3 className="text-base font-semibold">{t("title")}</h3>
              <p className="text-pretty text-sm text-muted-foreground">
                {t("description")}
              </p>
              <DocLink path="configuration/browser_detection" />
            </div>
            <Button
              size="sm"
              disabled={testable.length === 0}
              onClick={() => testable.forEach((source) => void test(source))}
            >
              {t("action.testAll")}
            </Button>
          </div>
          <ul ref={list} className="flex flex-col gap-3">
            {order.map((source, index) => {
              const { state, about, result, actions } = rows[source];
              return (
                <SourceRow
                  key={source}
                  source={source}
                  about={about}
                  state={state}
                  result={result}
                  isFirst={index === 0}
                  isLast={index === order.length - 1}
                  isHeld={heldIndex === index}
                  offset={offsetOf(index)}
                  handle={handleOf(index)}
                  onMove={(by) => void move(moveTo(order, source, index + by))}
                >
                  {actions}
                </SourceRow>
              );
            })}
          </ul>
        </section>
        <div className="flex min-w-0 flex-col gap-8">
          <section className="flex flex-col gap-3">
            <h3 className="text-base font-semibold">{t("plan.title")}</h3>
            <dl
              aria-live="polite"
              className="flex flex-col gap-3 text-pretty text-sm"
            >
              <div>
                <dt className="font-medium">{t("plan.watched")}</dt>
                <dd>{t(`watched.${plan.watched}`)}</dd>
              </div>
              <div>
                <dt className="font-medium">{t("plan.unwatched")}</dt>
                <dd>{t(`unwatched.${plan.unwatched}`)}</dd>
              </div>
            </dl>
            {(plan.unwatched === "nobody" || lost.length > 0) && (
              <Alert variant="warning">
                <LuTriangleAlert aria-hidden className="size-4" />
                <AlertDescription className="flex flex-col items-start gap-2 text-pretty">
                  {lost.length > 0 ? (
                    <>
                      {t("warning.notKept", {
                        cameras: new Intl.ListFormat(i18n.language).format(
                          lost,
                        ),
                      })}
                      <Link
                        to="/settings?page=globalRecording"
                        className="font-medium underline underline-offset-4"
                      >
                        {t("warning.whatToKeep")}
                      </Link>
                    </>
                  ) : (
                    t("warning.nobody")
                  )}
                </AlertDescription>
              </Alert>
            )}
          </section>
          <TestPicture
            name={seen && t(`source.${seen}`)}
            found={(seen && rows[seen].found) ?? []}
          />
        </div>
      </div>
      {more}
      <RestartDialog
        isOpen={isRestartOpen}
        onClose={() => setIsRestartOpen(false)}
        onRestart={() => sendRestart("restart")}
      />
    </div>
  );
}
