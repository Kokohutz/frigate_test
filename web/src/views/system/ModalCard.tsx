import axios from "axios";
import { ReactNode, useState } from "react";
import { Trans, useTranslation } from "react-i18next";
import { FaTriangleExclamation } from "react-icons/fa6";
import { LuCloud, LuSettings } from "react-icons/lu";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import useSWR from "swr";
import { MetricsCard } from "@/components/card/MetricsCard";
import { ModalBudget, ModalPlan } from "@/components/modal/ModalAccounts";
import { useModalFormats } from "@/components/modal/useModalFormats";
import { useModalProblem } from "@/components/modal/useModalProblem";
import { Button } from "@/components/ui/button";
import { useModal } from "@/hooks/use-modal";
import { useTimeText } from "@/hooks/use-time-text";
import { cn } from "@/lib/utils";
import type { FrigateConfig } from "@/types/frigateConfig";
import type { ModalBatch, ModalState } from "@/types/modal";
import { formatInferenceTime, formatRate } from "@/utils/detectionUtil";
import { getErrorMessage } from "@/utils/errorUtil";

const SETTINGS = "/settings?page=systemModal";
const SHOWN_BATCHES = 5;
const DAY = 24 * 60 * 60;
const SECTION =
  "flex min-w-0 flex-col gap-3 border-t border-secondary pt-4 text-sm lg:border-t-0 lg:pt-0";

/** What the GPU at Modal is doing, and what that costs. */
export default function ModalCard({ isActive }: { isActive: boolean }) {
  const { t } = useTranslation(["views/system"]);
  const { data: state } = useModal(isActive);

  // whoever doesn't know it finds it in the settings
  if (!state || (!state.enabled && state.accounts.length === 0)) {
    return null;
  }

  const accounts = state.accounts.filter(
    ({ workspace, enabled }) => workspace && enabled,
  );

  return (
    <MetricsCard
      title={t("detection.modal.title")}
      action={
        <Button
          asChild
          variant="ghost"
          size="icon"
          className="-mr-1 -mt-1 size-8 shrink-0"
        >
          <Link
            to={SETTINGS}
            aria-label={t("detection.modal.settings")}
            title={t("detection.modal.settings")}
          >
            <LuSettings className="size-4" />
          </Link>
        </Button>
      }
    >
      <div className="grid gap-x-8 gap-y-5 lg:grid-cols-2">
        <div className="flex min-w-0 flex-col gap-4">
          <Now state={state} />
          {accounts.length > 0 && <Today state={state} />}
          <ul className="flex flex-col gap-3">
            {accounts.map((account) => (
              <li key={account.name}>
                {state.accounts.length > 1 && (
                  <p className="mb-1.5 truncate text-sm">{account.name}</p>
                )}
                <ModalBudget account={account} />
              </li>
            ))}
          </ul>
          <ModalPlan state={state} />
        </div>
        <div className="flex min-w-0 flex-col gap-5">
          <Batches state={state} />
          <Listening state={state} />
        </div>
      </div>
    </MetricsCard>
  );
}

/** What all accounts together have cost today. */
function Today({ state }: { state: ModalState }) {
  const { t } = useTranslation(["views/system"]);
  const { formatDollars } = useModalFormats();
  const { spent_today, daily_limit } = state;

  return (
    <p
      className="flex flex-wrap items-baseline gap-x-1.5"
      data-testid="modal-today"
    >
      <span className="text-3xl font-semibold tabular-nums text-primary">
        {formatDollars(spent_today)}
      </span>
      <span className="text-sm text-muted-foreground">
        {daily_limit === null
          ? t("detection.modal.today")
          : t("detection.modal.todayLimited", {
              limit: formatDollars(daily_limit),
            })}
      </span>
    </p>
  );
}

function Now({ state }: { state: ModalState }) {
  const { t, i18n } = useTranslation(["views/system"]);
  const { live, phase } = state;
  const isAwake = phase === "awake";

  return (
    <div className="flex items-start gap-3 text-sm">
      <LuCloud
        aria-hidden
        className={cn(
          "mt-0.5 size-5 shrink-0",
          isAwake ? "text-selected" : "text-muted-foreground",
          phase === "waking" && "motion-safe:animate-pulse",
        )}
      />
      <div className="min-w-0 flex-1" role="status" data-testid="modal-now">
        <p className="text-pretty">
          <Doing state={state} />
        </p>
        {live && isAwake && (
          <p className="text-xs tabular-nums text-muted-foreground">
            {[
              t("detection.now.rate", {
                rate: formatRate(live.rate, i18n.language),
              }),
              ...(live.answer_time === null
                ? []
                : [
                    t("detection.modal.answerTime", {
                      time: formatInferenceTime(live.answer_time),
                    }),
                  ]),
              t("detection.now.answers", {
                count: live.answers,
                number: live.answers.toLocaleString(i18n.language),
              }),
            ].join(" · ")}
          </p>
        )}
        {state.enabled && !state.is_blocked && <Trouble state={state} />}
      </div>
    </div>
  );
}

/** One sentence about what's going on. */
function Doing({ state }: { state: ModalState }) {
  const { t } = useTranslation(["views/system"]);
  const { data: config } = useSWR<FrigateConfig>("config");
  const timeText = useTimeText();
  const { formatDay } = useModalFormats();
  const { gpu } = state;
  const ready = state.accounts.filter(
    ({ is_ready, enabled }) => is_ready && enabled,
  );

  if (!state.enabled) {
    return t("detection.modal.doing.off");
  }

  if (state.is_blocked) {
    return t("detection.modal.doing.localMode");
  }

  if (ready.length === 0) {
    return (
      <Trans
        ns="views/system"
        i18nKey="detection.modal.doing.notReady"
        components={{
          settings: <Link className="text-selected underline" to={SETTINGS} />,
        }}
      />
    );
  }

  if (state.phase === "waking") {
    if (state.is_watched) {
      return t("detection.modal.doing.wakingLive", { gpu });
    }

    const isForBatch =
      state.is_batch_wanted ||
      !config?.modal?.unwatched ||
      (state.next_batch !== null && state.next_batch <= Date.now() / 1000);
    return isForBatch
      ? t("detection.modal.doing.waking", { gpu })
      : t("detection.modal.doing.wakingUnwatched", { gpu });
  }

  if (state.phase === "awake") {
    return state.batch
      ? t(
          state.batch.packages
            ? "detection.modal.doing.packages"
            : state.batch.plates
              ? "detection.modal.doing.plates"
              : state.batch.people
                ? "detection.modal.doing.people"
                : "detection.modal.doing.batch",
          { gpu },
        )
      : t("detection.modal.doing.live", { gpu });
  }

  if (ready.every(({ seconds_left_today }) => seconds_left_today === 0)) {
    // days begin everywhere at the same time there
    const tomorrow = Math.ceil(Date.now() / 1000 / DAY) * DAY;
    return state.seconds_today === 0
      ? t("detection.modal.doing.noCredit", {
          date: formatDay(state.renews_at),
        })
      : t("detection.modal.doing.noMoney", {
          time: timeText(tomorrow, "minute"),
        });
  }

  return state.is_saving
    ? t("detection.modal.doing.saving", { gpu })
    : t("detection.modal.doing.asleep", { gpu });
}

/** What went wrong, and when it goes on. */
function Trouble({
  state,
}: {
  state: Pick<ModalState, "problem" | "paused_until">;
}) {
  const { t } = useTranslation(["views/system"]);
  const timeText = useTimeText();
  const problem = useModalProblem(state.problem);

  if (!problem) {
    return null;
  }

  return (
    <p className="mt-1.5 flex items-start gap-1.5 text-pretty text-xs text-primary-variant">
      <FaTriangleExclamation
        className="mt-0.5 size-3 shrink-0 text-yellow-500"
        aria-hidden
      />
      <span>
        {problem}
        {state.paused_until !== null && (
          <>
            {" "}
            {t("detection.modal.pausedUntil", {
              time: timeText(state.paused_until, "moment"),
            })}
          </>
        )}
      </span>
    </p>
  );
}

function hasReadyAccount(state: ModalState): boolean {
  return state.accounts.some(({ is_ready, enabled }) => is_ready && enabled);
}

function Batches({ state }: { state: ModalState }) {
  const { t, i18n } = useTranslation(["views/system"]);
  const timeText = useTimeText();
  const { mutate } = useModal();
  const [isSending, setIsSending] = useState(false);

  // recordings are left out, or nothing needs them
  if (state.next_batch === null && state.batches.length === 0) {
    return null;
  }

  const {
    recordings = 0,
    people = 0,
    plates = 0,
    packages = 0,
  } = state.batch ?? {};
  const isReady = hasReadyAccount(state);

  const start = async () => {
    setIsSending(true);

    try {
      await axios.post("modal/batch");
    } catch (error) {
      toast.error(getErrorMessage(error), { position: "top-center" });
    }

    await mutate();
    setIsSending(false);
  };

  return (
    <section className={SECTION}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h4>{t("detection.modal.batches.title")}</h4>
          <p className="text-pretty text-muted-foreground">
            {state.batch
              ? // first the recordings, then the people, the plates, and the packages
                packages > 0
                ? t("detection.modal.batches.runningPackages", {
                    count: packages,
                    number: packages.toLocaleString(i18n.language),
                  })
                : plates > 0
                  ? t("detection.modal.batches.runningPlates", {
                      count: plates,
                      number: plates.toLocaleString(i18n.language),
                    })
                  : people > 0
                    ? t("detection.modal.batches.runningPeople", {
                        count: people,
                        number: people.toLocaleString(i18n.language),
                      })
                    : t("detection.modal.batches.running", {
                        count: recordings,
                      })
              : state.next_batch !== null
                ? t("detection.modal.batches.next", {
                    time: timeText(state.next_batch, "moment"),
                  })
                : isReady && t("detection.modal.batches.off")}
          </p>
        </div>
        {state.next_batch !== null && (
          <Button
            size="sm"
            className="shrink-0"
            disabled={isSending || state.is_batch_wanted || !!state.batch}
            onClick={start}
          >
            {t("detection.modal.batches.start")}
          </Button>
        )}
      </div>
      {state.batches.length > 0 && (
        <ul className="flex flex-col gap-2">
          {state.batches.slice(0, SHOWN_BATCHES).map((batch) => (
            <Batch
              key={batch.started_at}
              batch={batch}
              account={state.accounts.length > 1 ? batch.account || null : null}
            >
              {timeText(batch.started_at, "moment")}
            </Batch>
          ))}
        </ul>
      )}
    </section>
  );
}

function Batch({
  batch,
  account,
  children,
}: {
  batch: ModalBatch;
  /** Who has paid for it, if that's not clear. */
  account: string | null;
  children: ReactNode;
}) {
  const { t, i18n } = useTranslation(["views/system"]);
  const problem = useModalProblem(batch.problem);
  const clips = batch.clips ?? 0;
  const { people = 0, plates = 0, packages = 0 } = batch;
  const recordings = t("detection.kaggle.recordings", {
    count: batch.recordings,
    number: batch.recordings.toLocaleString(i18n.language),
  });

  return (
    <li className="flex gap-3" data-testid="modal-batch">
      <time
        className="min-w-16 shrink-0 tabular-nums text-muted-foreground"
        dateTime={new Date(batch.started_at * 1000).toISOString()}
      >
        {children}
      </time>
      <span className="min-w-0 flex-1 text-pretty">
        {problem ??
          (batch.found > 0
            ? t("detection.modal.batches.found", {
                recordings,
                count: batch.found,
              })
            : (batch.recordings > 0 ||
                clips + people + plates + packages === 0) &&
              t("detection.modal.batches.foundNothing", { recordings }))}
        {clips > 0 &&
          ` ${t("detection.modal.batches.clips", {
            count: clips,
            number: clips.toLocaleString(i18n.language),
          })}`}
        {people > 0 &&
          ` ${t("detection.modal.batches.people", {
            count: people,
            number: people.toLocaleString(i18n.language),
          })}`}
        {batch.are_people_missing &&
          ` ${t(
            people > 0
              ? "detection.modal.batches.peopleStopped"
              : "detection.modal.batches.peopleMissing",
          )}`}
        {plates > 0 &&
          ` ${t("detection.modal.batches.plates", {
            count: plates,
            number: plates.toLocaleString(i18n.language),
          })}`}
        {batch.are_plates_missing &&
          ` ${t(
            plates > 0
              ? "detection.modal.batches.platesStopped"
              : "detection.modal.batches.platesMissing",
          )}`}
        {packages > 0 &&
          ` ${t("detection.modal.batches.packages", {
            count: packages,
            number: packages.toLocaleString(i18n.language),
          })}`}
        {batch.are_packages_missing &&
          ` ${t(
            packages > 0
              ? "detection.modal.batches.packagesStopped"
              : "detection.modal.batches.packagesMissing",
          )}`}
        {account && (
          <span className="block truncate text-xs text-muted-foreground">
            {account}
          </span>
        )}
      </span>
      <Cents dollars={batch.dollars} />
    </li>
  );
}

function Cents({ dollars }: { dollars: number }) {
  const { t, i18n } = useTranslation(["views/system"]);
  const cents = dollars * 100;

  return (
    <span className="shrink-0 tabular-nums text-muted-foreground">
      {t("detection.modal.batches.cents", {
        cents: cents.toLocaleString(i18n.language, {
          maximumFractionDigits: cents < 1 ? 2 : cents < 10 ? 1 : 0,
        }),
      })}
    </span>
  );
}

/** What the small machine does that listens to recordings, and what that costs. */
function Listening({ state }: { state: ModalState }) {
  const { t, i18n } = useTranslation(["views/system"]);
  const { listening } = state;
  const { recordings, sounds } = listening;

  if (!listening.enabled || !hasReadyAccount(state)) {
    return null;
  }

  return (
    <section className={SECTION} data-testid="modal-listening">
      <div>
        <h4>{t("detection.modal.listening.title")}</h4>
        <p className="text-pretty text-muted-foreground" role="status">
          {listening.phase === "asleep"
            ? t("detection.modal.listening.asleep")
            : t("detection.modal.listening.active")}
        </p>
        <Trouble state={listening} />
      </div>
      <p className="flex gap-3">
        <span className="min-w-16 shrink-0 text-muted-foreground">
          {t("detection.modal.listening.today")}
        </span>
        <span className="min-w-0 flex-1 text-pretty">
          {recordings === 0
            ? t("detection.modal.listening.nothing")
            : t("detection.modal.listening.heard", {
                recordings: t("detection.kaggle.recordings", {
                  count: recordings,
                  number: recordings.toLocaleString(i18n.language),
                }),
                sounds: t("detection.modal.listening.sounds", {
                  count: sounds,
                  number: sounds.toLocaleString(i18n.language),
                }),
              })}
        </span>
        {listening.spent > 0 && <Cents dollars={listening.spent} />}
      </p>
    </section>
  );
}
