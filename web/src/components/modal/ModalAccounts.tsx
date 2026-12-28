import axios from "axios";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { FaTriangleExclamation } from "react-icons/fa6";
import { LuCheck, LuExternalLink } from "react-icons/lu";
import { toast } from "sonner";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useModal } from "@/hooks/use-modal";
import { useTimeText } from "@/hooks/use-time-text";
import { cn } from "@/lib/utils";
import type {
  ModalAccount,
  ModalSetup,
  ModalSetupStep,
  ModalState,
} from "@/types/modal";
import { getErrorMessage } from "@/utils/errorUtil";
import { useModalProblem } from "./useModalProblem";

const TOKEN_PAGE = "https://modal.com/settings/tokens";
const STEPS: ModalSetupStep[] = ["sign_in", "publish", "key"];

export function ModalAccountsTitle() {
  const { t } = useTranslation(["config/global"]);

  return <h4 className="text-md font-semibold">{t("modal.accounts.label")}</h4>;
}

/** The saved accounts, how much each has used, and what it takes to use them. */
export default function ModalAccounts() {
  const { t } = useTranslation(["views/settings"]);
  const { data: state, error } = useModal();

  if (!state) {
    return error ? (
      <p className="text-sm text-muted-foreground">{t("modal.failed")}</p>
    ) : (
      <Skeleton className="h-24 w-full max-w-5xl rounded-lg" />
    );
  }

  if (state.accounts.length === 0) {
    return (
      <div className="flex max-w-prose flex-col items-start gap-3 text-sm">
        <ol className="flex list-decimal flex-col gap-2 pl-5 text-muted-foreground marker:tabular-nums">
          <li className="text-pretty">{t("modal.start.token")}</li>
          <li className="text-pretty">{t("modal.start.save")}</li>
          <li className="text-pretty">{t("modal.start.setUp")}</li>
        </ol>
        <TokenLink />
      </div>
    );
  }

  return (
    <div className="flex max-w-5xl flex-col gap-4">
      {state.is_count_lost && <Warning>{t("modal.countLost")}</Warning>}
      <ModalPlan state={state} />
      <ul className="flex flex-col divide-y divide-secondary">
        {state.accounts.map((account) => (
          <Account
            key={account.name}
            account={account}
            isBlocked={state.is_blocked}
          />
        ))}
      </ul>
      <p className="max-w-prose text-pretty text-xs text-muted-foreground">
        {t("modal.more")}
      </p>
      <TokenLink />
    </div>
  );
}

function TokenLink() {
  const { t } = useTranslation(["views/settings"]);

  return (
    <a
      className="self-start text-xs text-primary-variant"
      href={TOKEN_PAGE}
      target="_blank"
      rel="noopener noreferrer"
    >
      {t("modal.getToken")}
      <LuExternalLink className="ml-2 inline-flex size-3" />
    </a>
  );
}

type AccountProps = { account: ModalAccount; isBlocked: boolean };

function Account({ account, isBlocked }: AccountProps) {
  const { t } = useTranslation(["views/settings"]);
  const { mutate } = useModal();
  const [isSending, setIsSending] = useState(false);
  const { name, setup, workspace } = account;
  const isRunning = setup !== null && setup.finished_at === null;

  const send = async (method: "post" | "delete") => {
    setIsSending(true);

    try {
      await axios[method](`modal/accounts/${encodeURIComponent(name)}/publish`);
    } catch (error) {
      toast.error(getErrorMessage(error), { position: "top-center" });
    }

    await mutate();
    setIsSending(false);
  };

  return (
    <li
      className="flex flex-col gap-3 py-4 first:pt-0 last:pb-0"
      data-testid="modal-account"
    >
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-3">
        <div className="min-w-0 flex-1 basis-56 text-sm">
          <h5 className="truncate font-medium" title={name}>
            {name}
          </h5>
          <p className="flex items-start gap-1.5 text-pretty text-muted-foreground">
            {!isRunning && <Status account={account} isBlocked={isBlocked} />}
          </p>
        </div>
        <div className="flex max-w-full flex-wrap gap-2">
          {account.is_ready && !isRunning && (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              disabled={isSending || isBlocked}
              onClick={() => send("delete")}
            >
              {t("modal.remove")}
            </Button>
          )}
          <Button
            type="button"
            size="sm"
            variant={account.is_ready ? "default" : "select"}
            disabled={isSending || isRunning || isBlocked || !account.has_login}
            onClick={() => send("post")}
          >
            {isRunning && <ActivityIndicator className="mr-2 size-4" />}
            {isRunning
              ? setup.action === "remove"
                ? t("modal.removing")
                : t("modal.settingUp")
              : account.is_ready
                ? t("modal.setUpAgain")
                : t("modal.setUp")}
          </Button>
        </div>
      </div>
      {isRunning && setup.action === "publish" && <Steps setup={setup} />}
      {setup?.problem && <SetupProblem setup={setup} />}
      {workspace && <ModalBudget account={account} />}
    </li>
  );
}

function Status({ account, isBlocked }: AccountProps) {
  const { t } = useTranslation(["views/settings"]);

  if (isBlocked) {
    return t("modal.status.localMode");
  }

  if (!account.has_login) {
    return t("modal.status.noLogin");
  }

  if (!account.is_ready) {
    return t("modal.status.notReady");
  }

  return (
    <>
      <LuCheck className="mt-0.5 size-4 shrink-0 text-success" aria-hidden />
      <span className="min-w-0 [overflow-wrap:anywhere]">
        {!account.enabled
          ? t("modal.status.off")
          : account.is_outdated
            ? t("modal.status.outdated", { workspace: account.workspace })
            : t("modal.status.ready", { workspace: account.workspace })}
      </span>
    </>
  );
}

function Steps({ setup }: { setup: ModalSetup }) {
  const { t } = useTranslation(["views/settings"]);
  const current = Math.max(
    0,
    STEPS.findIndex((step) => step === setup.step),
  );
  const names = [
    t("modal.step.signIn"),
    t("modal.step.publish"),
    t("modal.step.key"),
  ];

  return (
    <div role="status" className="text-sm">
      <ol className="grid grid-cols-[1fr_3fr_1fr] gap-1 text-xs">
        {STEPS.map((step, index) => (
          <li
            key={step}
            aria-current={index === current ? "step" : undefined}
            className={cn(
              "min-w-0",
              index > current && "text-muted-foreground",
              index === current && "font-medium",
            )}
          >
            <div className="mb-1.5 h-1 overflow-hidden rounded-full bg-secondary">
              <div
                className={cn(
                  "h-full rounded-full bg-selected transition-[width] duration-200",
                  // nobody knows how far it is
                  index === current && "motion-safe:animate-pulse",
                )}
                style={{ width: index > current ? 0 : "100%" }}
              />
            </div>
            <span className="block truncate" title={names[index]}>
              {names[index]}
            </span>
          </li>
        ))}
      </ol>
      {setup.step === "publish" && (
        <p className="mt-2 text-pretty text-muted-foreground">
          {t("modal.step.patience")}
        </p>
      )}
    </div>
  );
}

function SetupProblem({ setup }: { setup: ModalSetup }) {
  const problem = useModalProblem(setup.problem);

  return (
    <Warning>
      {problem}
      {setup.message && (
        <span className="mt-0.5 block text-xs text-muted-foreground [overflow-wrap:anywhere]">
          {setup.message}
        </span>
      )}
    </Warning>
  );
}

function Warning({ children }: { children: React.ReactNode }) {
  return (
    <div role="alert" className="flex items-start gap-2.5 text-sm">
      <FaTriangleExclamation
        className="mt-0.5 size-4 shrink-0 text-yellow-500"
        aria-hidden
      />
      <p className="max-w-prose text-pretty">{children}</p>
    </div>
  );
}

/** What's left of the credit, and who says so. */
export function ModalBudget({ account }: { account: ModalAccount }) {
  const { t } = useTranslation(["views/settings"]);
  const { data: state } = useModal();
  const timeText = useTimeText();
  const { formatDollars, formatDay } = useFormats();
  const problem = useModalProblem(account.problem);
  const { spent, limit, checked_at, billed } = account;
  const left = Math.max(0, limit - spent);
  const minutes = Math.floor(account.seconds_left_today / 60);
  const text = t("modal.budget.left", {
    left: formatDollars(left),
    limit: formatDollars(limit),
    date: state ? formatDay(state.renews_at) : "",
  });

  return (
    <div className="text-sm">
      <div
        role="meter"
        aria-label={t("modal.budget.label")}
        aria-valuemin={0}
        aria-valuemax={limit}
        aria-valuenow={left}
        aria-valuetext={text}
        className="h-1.5 overflow-hidden rounded-full bg-secondary"
      >
        <div
          className="h-full rounded-full bg-selected transition-[width] duration-500"
          style={{ width: `${(left / limit) * 100}%` }}
        />
      </div>
      <p className="mt-1.5 flex flex-wrap justify-between gap-x-4 text-xs tabular-nums text-primary-variant">
        <span>{text}</span>
        <span>
          {minutes > 0
            ? t("modal.budget.today", { count: minutes })
            : t("modal.budget.nothingToday")}
        </span>
      </p>
      <p className="text-pretty text-xs tabular-nums text-muted-foreground">
        {checked_at === null
          ? t("modal.budget.ownCount")
          : t("modal.budget.checked", { time: timeText(checked_at, "moment") })}
      </p>
      {billed >= 0.01 && (
        <Notice>
          {t("modal.budget.billed", { dollars: formatDollars(billed) })}
        </Notice>
      )}
      {problem && (
        <Notice>
          {problem} {t("modal.budget.othersTakeOver")}
        </Notice>
      )}
    </div>
  );
}

function Notice({ children }: { children: React.ReactNode }) {
  return (
    <p className="mt-1.5 flex items-start gap-1.5 text-pretty text-xs text-primary-variant">
      <FaTriangleExclamation
        className="mt-0.5 size-3 shrink-0 text-yellow-500"
        aria-hidden
      />
      <span>{children}</span>
    </p>
  );
}

/** What all accounts together are enough for. */
export function ModalPlan({ state }: { state: ModalState }) {
  const { t, i18n } = useTranslation(["views/settings"]);
  const { formatDollars } = useFormats();
  // the same one could be in the settings twice
  const accounts = [
    ...new Map(
      state.accounts
        .filter(({ is_ready, enabled }) => is_ready && enabled)
        .map((account) => [account.workspace, account]),
    ).values(),
  ];

  if (accounts.length === 0 || state.is_blocked || !state.enabled) {
    return null;
  }

  const sum = (get: (account: ModalAccount) => number) =>
    accounts.reduce((total, account) => total + get(account), 0);
  const minutes = Math.round(sum((account) => account.seconds_today) / 60);
  const formatTime = (minutes: number) =>
    minutes < 90
      ? t("modal.plan.minutes", { count: Math.round(minutes) })
      : t("modal.plan.hours", {
          count: Math.round(minutes / 6) / 10,
          number: (minutes / 60).toLocaleString(i18n.language, {
            maximumFractionDigits: 1,
          }),
        });

  return (
    <p className="text-pretty text-sm tabular-nums text-primary-variant">
      {accounts.length > 1 &&
        `${t("modal.plan.together", {
          count: accounts.length,
          dollars: formatDollars(
            sum(({ limit, spent }) => Math.max(0, limit - spent)),
          ),
        })} `}
      {t("modal.plan.today", { time: formatTime(minutes) })}
      {state.next_batch !== null &&
        ` ${t("modal.plan.batches", {
          time: formatTime(state.batch_pause / 60),
        })}`}
    </p>
  );
}

function useFormats() {
  const { i18n } = useTranslation();

  return {
    formatDollars: (dollars: number) =>
      dollars.toLocaleString(i18n.language, {
        style: "currency",
        currency: "USD",
        currencyDisplay: "narrowSymbol",
      }),
    // a month starts at the same moment for everybody at Modal
    formatDay: (time: number) =>
      new Date(time * 1000).toLocaleDateString(i18n.language, {
        month: "long",
        day: "numeric",
        timeZone: "UTC",
      }),
  };
}
