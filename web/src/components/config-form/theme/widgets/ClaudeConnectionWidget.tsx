// How to reach Claude: over the chat API or through the Claude Agent SDK. Shows what
// each of them needs, downloads the SDK, and tries out what's in the form
import type { WidgetProps } from "@rjsf/utils";
import axios from "axios";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { LuExternalLink } from "react-icons/lu";
import useSWR from "swr";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { cn } from "@/lib/utils";
import type { ConfigFormContext, JsonObject } from "@/types/configForm";
import { CheckResult } from "./CheckResult";

const KEY_PAGE = "https://platform.claude.com/settings/keys";
const WAYS = ["chat", "agent_sdk"] as const;

type Way = (typeof WAYS)[number];

type Sdk = {
  state: "missing" | "installing" | "ready" | "failed" | "unsupported";
  version: string;
  /** Bytes to download, null if there's nothing for this processor. */
  size: number | null;
  /** The downloaded part, from 0 to 1. */
  progress: number | null;
  problem: string | null;
};

type Answer =
  | { success: true; answer: string; seconds: number }
  | { success: false; message: string };

type Test =
  | { status: "running" }
  /** The server didn't answer. */
  | { status: "failed" }
  | { status: "done"; answer: Answer };

/** Get the settings that belong to the field, with where they are. */
function findEntry(id: string, formData: unknown) {
  const [, name, index] =
    id.match(/^root_(.+?)(?:_router_accounts_(\d+))?_anthropic_api$/) ?? [];
  const provider = (formData as JsonObject | undefined)?.[name] as
    JsonObject | undefined;

  if (index === undefined) {
    return { name, account: null, entry: provider };
  }

  const accounts = (provider?.router as JsonObject | undefined)?.accounts;
  const entry = (accounts as JsonObject[] | undefined)?.[Number(index)];
  return { name, account: (entry?.name as string) ?? "", entry };
}

export function ClaudeConnectionWidget({
  id,
  value,
  disabled,
  readonly,
  onChange,
  registry,
}: WidgetProps) {
  const { t, i18n } = useTranslation(["views/settings"]);
  const way: Way = value === "agent_sdk" ? "agent_sdk" : "chat";
  const isLocked = disabled || readonly;
  const { data: sdk, mutate } = useSWR<Sdk>("genai/agent_sdk", {
    refreshInterval: (state) => (state?.state === "installing" ? 1000 : 0),
  });

  const formContext = registry?.formContext as ConfigFormContext | undefined;
  const { name, account, entry } = findEntry(id, formContext?.formData);
  const settings = {
    model: entry?.model || null,
    api_key: entry?.api_key || null,
    base_url: entry?.base_url || null,
    provider_options: entry?.provider_options ?? {},
    runtime_options: entry?.runtime_options ?? {},
    anthropic_api: way,
  };
  // a result says nothing about other settings
  const tested = JSON.stringify(settings);
  const [test, setTest] = useState<(Test & { tested: string }) | null>(null);
  const result = test?.tested === tested ? test : null;

  const run = async () => {
    setTest({ status: "running", tested });

    try {
      const { data } = await axios.post<Answer>("genai/try_claude", {
        ...settings,
        name,
        account,
      });
      setTest({ status: "done", answer: data, tested });
    } catch {
      setTest({ status: "failed", tested });
    }
  };

  const install = () =>
    mutate(axios.post<Sdk>("genai/agent_sdk").then(({ data }) => data)).catch(
      () => undefined,
    );

  const size = `${Math.round((sdk?.size ?? 160e6) / 1e6).toLocaleString(i18n.language)} MB`;
  const missing = !settings.model
    ? t("configForm.claude.needsModel")
    : way === "agent_sdk" && sdk && sdk.state !== "ready"
      ? t("configForm.claude.needsSdk")
      : null;

  return (
    <div className="flex max-w-xl flex-col gap-4">
      <RadioGroup
        id={id}
        className="gap-4"
        value={way}
        disabled={isLocked}
        onValueChange={onChange}
      >
        {WAYS.map((option) => (
          <div key={option} className="flex gap-3">
            <RadioGroupItem
              id={`${id}-${option}`}
              value={option}
              aria-describedby={`${id}-${option}-about`}
              className="mt-0.5 shrink-0"
            />
            <div className="min-w-0 text-sm">
              <label
                htmlFor={`${id}-${option}`}
                className={cn("font-medium", !isLocked && "cursor-pointer")}
              >
                {option === "chat"
                  ? t("configForm.claude.chat.title")
                  : t("configForm.claude.agent_sdk.title")}
              </label>
              <div
                id={`${id}-${option}-about`}
                className="mt-0.5 space-y-0.5 text-pretty text-muted-foreground"
              >
                <p>
                  {option === "chat"
                    ? t("configForm.claude.chat.about")
                    : t("configForm.claude.agent_sdk.about")}
                </p>
                <p>
                  {option === "chat"
                    ? t("configForm.claude.chat.needs")
                    : t("configForm.claude.agent_sdk.needs", { size })}
                </p>
              </div>
              {option === "agent_sdk" && way === option && sdk && (
                <SdkState
                  sdk={sdk}
                  size={size}
                  isLocked={isLocked}
                  onInstall={install}
                />
              )}
            </div>
          </div>
        ))}
      </RadioGroup>

      <div className="flex flex-col items-start gap-2">
        <Button
          type="button"
          disabled={isLocked || !!missing || result?.status === "running"}
          onClick={run}
        >
          {result?.status === "running"
            ? t("configForm.claude.testing")
            : t("configForm.claude.test")}
        </Button>
        <div role="status" className="w-full">
          {result?.status === "failed" ? (
            <CheckResult isGood={false}>
              {t("configForm.claude.failed")}
            </CheckResult>
          ) : result?.status === "done" ? (
            result.answer.success ? (
              <CheckResult isGood>
                {t("configForm.claude.works", {
                  answer: result.answer.answer.replace(/\.$/, ""),
                  seconds: result.answer.seconds.toLocaleString(i18n.language),
                  interpolation: { escapeValue: false },
                })}
              </CheckResult>
            ) : (
              <CheckResult isGood={false} details={result.answer.message}>
                {t("configForm.claude.problem")}
              </CheckResult>
            )
          ) : (
            <p className="text-pretty text-xs text-muted-foreground">
              {missing ?? t("configForm.claude.testAbout")}
            </p>
          )}
        </div>
      </div>

      <div className="space-y-1 text-xs">
        <p className="text-pretty text-muted-foreground">
          {t("configForm.claude.noSubscription")}
        </p>
        <a
          className="inline-flex items-center gap-2 text-primary-variant"
          href={KEY_PAGE}
          target="_blank"
          rel="noopener noreferrer"
        >
          {t("configForm.claude.getKey")}
          <LuExternalLink className="size-3" />
        </a>
      </div>
    </div>
  );
}

type SdkStateProps = {
  sdk: Sdk;
  size: string;
  isLocked?: boolean;
  onInstall: () => void;
};

/** Whether the SDK is there, and what to do if it isn't. */
function SdkState({ sdk, size, isLocked, onInstall }: SdkStateProps) {
  const { t } = useTranslation(["views/settings"]);
  const percent = Math.floor((sdk.progress ?? 0) * 100);
  const progressText =
    percent < 100
      ? t("configForm.claude.sdk.downloading", { percent })
      : t("configForm.claude.sdk.installing");

  return (
    <div className="mt-3 flex flex-col items-start gap-2">
      {sdk.state === "ready" && (
        <CheckResult isGood>
          {t("configForm.claude.sdk.ready", { version: sdk.version })}
        </CheckResult>
      )}
      {sdk.state === "unsupported" && (
        <CheckResult isGood={false}>
          {t("configForm.claude.sdk.unsupported")}
        </CheckResult>
      )}
      {sdk.state === "failed" && (
        <CheckResult isGood={false} details={sdk.problem ?? undefined}>
          {t("configForm.claude.sdk.failed")}
        </CheckResult>
      )}
      {sdk.state === "installing" && (
        <div className="w-full space-y-1.5">
          <p className="tabular-nums">{progressText}</p>
          <Progress className="h-2" value={percent} aria-label={progressText} />
        </div>
      )}
      {(sdk.state === "missing" || sdk.state === "failed") && (
        <Button
          type="button"
          variant="outline"
          disabled={isLocked}
          onClick={onInstall}
        >
          {sdk.state === "failed"
            ? t("configForm.claude.sdk.downloadAgain")
            : t("configForm.claude.sdk.download", { size })}
        </Button>
      )}
    </div>
  );
}
