import { type ReactNode, useId } from "react";
import { useTranslation } from "react-i18next";
import { LuTriangleAlert } from "react-icons/lu";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
} from "@/components/ui/select";
import {
  BUILT_IN,
  examsFor,
  findChoices,
  findCurrent,
  isMute,
  NEEDS,
  type Way,
} from "@/lib/ai-providers/plan";
import type {
  AiProvider,
  AiProviders,
  Trial,
  TrialResult,
} from "@/types/aiProviders";
import type { FrigateConfig, GenAIRole } from "@/types/frigateConfig";
import Pipe from "./Pipe";
import TrialLine from "./TrialLine";

const NOBODY = "|nobody";
const SERVER = "|server";

type JobRowProps = {
  job: GenAIRole;
  config: FrigateConfig;
  providers: AiProvider[];
  offers: AiProviders["offers"];
  isSaving: boolean;
  /** What else there is to know, like that nothing uses this yet. */
  note: ReactNode;
  makerName: (provider: string) => string;
  resultOf: (trial: Trial) => TrialResult | null | undefined;
  onAssign: (way: Way | "server" | null) => void;
  onTest: (trials: Trial[]) => void;
};

/** A job, who does it, and whether that works. */
export default function JobRow({
  job,
  config,
  providers,
  offers,
  isSaving,
  note,
  makerName,
  resultOf,
  onAssign,
  onTest,
}: JobRowProps) {
  const { t } = useTranslation(["views/aiProviders"]);
  const id = useId();
  const choices = findChoices(job, providers);
  const current = findCurrent(job, providers, config);
  const way = current === "server" ? null : current;
  const provider = providers.find(({ name }) => name === way?.provider);

  const nameOf = ({ provider, picturesBy }: Way) =>
    picturesBy ? t("with", { name: provider, helper: picturesBy }) : provider;

  const groups = [
    { key: "alone", ways: choices.alone },
    { key: "helped", ways: choices.helped },
    { key: "newModels", ways: choices.newModels },
  ] as const;
  const ways = groups.flatMap(({ ways }) => ways);
  // whoever has the job stays in the list, even if they can't do it
  const isListed = !way || ways.some(({ id }) => id === way.id);

  const choose = (value: string) =>
    onAssign(
      value === NOBODY
        ? null
        : value === SERVER
          ? "server"
          : (ways.find(({ id }) => id === value) ?? null),
    );

  const sees = way?.picturesBy ? true : (provider?.abilities.see.can ?? null);
  const trials = way ? examsFor(job, way.provider, way.picturesBy, sees) : [];
  const shown = trials.flatMap((trial) => {
    const result = resultOf(trial);
    return result === undefined ? [] : [{ trial, result }];
  });
  const isRunning = shown.some(({ result }) => !result);

  const { must, pictures } = NEEDS[job];
  const lacks =
    must && provider?.abilities[must].can === false
      ? must
      : job === "descriptions" && provider && isMute(provider)
        ? "write"
        : pictures === "needed" && provider && sees === false
          ? "see"
          : null;
  // nobody here can do it, so others are named that could
  const able = ways.length
    ? []
    : Object.entries(offers)
        .filter(([, abilities]) => abilities.includes(must ?? "see"))
        .map(([provider]) => makerName(provider));

  return (
    <li data-job={job} className="flex flex-col gap-3 py-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between sm:gap-6">
        <div className="min-w-0 max-w-prose text-pretty text-sm">
          <label htmlFor={id} className="text-base font-medium">
            {t(`job.${job}.title`)}
          </label>
          <p className="text-muted-foreground">{t(`job.${job}.about`)}</p>
        </div>
        <div className="flex w-full shrink-0 items-center gap-2 sm:w-72">
          <Select
            value={
              current === "server" ? SERVER : current ? current.id : NOBODY
            }
            disabled={isSaving}
            onValueChange={choose}
          >
            <SelectTrigger id={id} className="h-11 min-w-0 flex-1 text-left">
              <span className="truncate">
                {current === "server"
                  ? t("server")
                  : way
                    ? nameOf(way)
                    : t("nobody")}
              </span>
            </SelectTrigger>
            <SelectContent className="max-w-[calc(100vw-1rem)]">
              {way && !isListed && (
                <SelectItem value={way.id}>{nameOf(way)}</SelectItem>
              )}
              {groups.map(
                ({ key, ways }) =>
                  ways.length > 0 && (
                    <SelectGroup key={key}>
                      <SelectLabel className="text-pretty text-xs font-normal text-muted-foreground">
                        {t(`group.${key}`)}
                      </SelectLabel>
                      {ways.map((way) => (
                        <SelectItem
                          key={way.id}
                          value={way.id}
                          textValue={nameOf(way)}
                          className="min-h-11"
                        >
                          <span className="block [overflow-wrap:anywhere]">
                            {way.isNewModel ? way.model : nameOf(way)}
                          </span>
                          <span className="block text-xs text-muted-foreground [overflow-wrap:anywhere]">
                            {way.isNewModel
                              ? t("newModel", { name: way.provider })
                              : way.model}
                          </span>
                        </SelectItem>
                      ))}
                    </SelectGroup>
                  ),
              )}
              {choices.unable.length > 0 && (
                <SelectGroup>
                  <SelectLabel className="text-xs font-normal text-muted-foreground">
                    {t("group.unable")}
                  </SelectLabel>
                  {choices.unable
                    .filter(({ provider }) => provider !== way?.id)
                    .map(({ provider, lacks }) => (
                      <SelectItem
                        key={provider}
                        value={`|${provider}`}
                        disabled
                        className="min-h-11"
                      >
                        <span className="block">{provider}</span>
                        <span className="block text-xs">
                          {t(`lacks.${lacks}`)}
                        </span>
                      </SelectItem>
                    ))}
                </SelectGroup>
              )}
              <SelectGroup>
                {BUILT_IN[job] ? (
                  <SelectItem value={SERVER} className="min-h-11">
                    {t("server")}
                  </SelectItem>
                ) : null}
                {(!BUILT_IN[job] || current === null) && (
                  <SelectItem value={NOBODY} className="min-h-11">
                    {t("nobody")}
                  </SelectItem>
                )}
              </SelectGroup>
            </SelectContent>
          </Select>
          {isSaving && <ActivityIndicator size={18} />}
        </div>
      </div>
      {current && (
        <Pipe
          job={job}
          name={way?.provider ?? null}
          picturesBy={way?.picturesBy ?? null}
        />
      )}
      {lacks && way && (
        <Warning>{t(`cannot.${lacks}`, { name: way.provider })}</Warning>
      )}
      {current === "server" && (
        <p className="max-w-prose text-pretty text-sm text-muted-foreground">
          {t(`onServer.${job}`)}
        </p>
      )}
      {able.length > 0 && (
        <p className="max-w-prose text-pretty text-sm text-muted-foreground">
          {t("whoCould", { names: able.join(", ") })}
        </p>
      )}
      {note}
      {trials.length > 0 && !provider?.is_blocked && (
        <div className="flex flex-col items-start gap-3">
          <div role="status" className="flex flex-col gap-2 empty:hidden">
            {shown.map(({ trial, result }) => (
              <TrialLine key={trial.ability} trial={trial} result={result} />
            ))}
          </div>
          <Button
            size="sm"
            disabled={isRunning || isSaving}
            aria-label={t("testJob", { job: t(`job.${job}.title`) })}
            onClick={() => onTest(trials)}
          >
            {t(shown.length ? "testAgain" : "test")}
          </Button>
        </div>
      )}
      {provider?.is_blocked && (
        <Warning>{t("blocked", { name: provider.name })}</Warning>
      )}
    </li>
  );
}

function Warning({ children }: { children: ReactNode }) {
  return (
    <p className="flex max-w-prose items-start gap-2 text-pretty text-sm">
      <LuTriangleAlert
        aria-hidden
        className="mt-0.5 size-4 shrink-0 text-danger"
      />
      {children}
    </p>
  );
}
