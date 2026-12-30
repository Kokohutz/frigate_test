import { useTranslation } from "react-i18next";
import type { IconType } from "react-icons";
import {
  LuCheck,
  LuCircleHelp,
  LuEar,
  LuEye,
  LuSearch,
  LuWrench,
  LuX,
} from "react-icons/lu";
import { Button } from "@/components/ui/button";
import { ABILITIES } from "@/lib/ai-providers/plan";
import { cn } from "@/lib/utils";
import type {
  Ability,
  AiProvider,
  Known,
  Trial,
  TrialResult,
} from "@/types/aiProviders";
import TrialLine from "./TrialLine";

const ICONS: Record<Ability, IconType> = {
  see: LuEye,
  tools: LuWrench,
  embed: LuSearch,
  hear: LuEar,
};

type AbilityListProps = {
  providers: AiProvider[];
  makerName: (provider: string) => string;
  resultOf: (trial: Trial) => TrialResult | null | undefined;
  onTest: (trials: Trial[]) => void;
};

/** What each provider can do, and how that's known. */
export default function AbilityList({
  providers,
  makerName,
  resultOf,
  onTest,
}: AbilityListProps) {
  const { t } = useTranslation(["views/aiProviders"]);

  return (
    <ul className="divide-y divide-secondary-highlight">
      {providers.map((provider) => {
        const { name, model, abilities, is_blocked } = provider;
        const all = ABILITIES.map((ability) => ({
          name,
          ability,
          pictures_by: null,
        }));
        const shown = all.flatMap((trial) => {
          const result = resultOf(trial);
          return result === undefined ? [] : [{ trial, result }];
        });
        // whatever is sure to fail would only cost time
        const worthwhile = all.filter(({ ability }) => {
          const { can, source } = abilities[ability];
          return can !== false || source === "test";
        });

        return (
          <li
            key={name}
            data-provider={name}
            className="flex flex-col gap-3 py-4"
          >
            <div className="flex flex-col gap-3 md:flex-row md:items-center md:gap-6">
              <div className="min-w-0 flex-1 text-sm">
                <p className="font-medium [overflow-wrap:anywhere]">{name}</p>
                <p className="text-muted-foreground [overflow-wrap:anywhere]">
                  {[makerName(provider.provider), model]
                    .filter(Boolean)
                    .join(", ")}
                </p>
              </div>
              <ul className="grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-4 md:w-[28rem]">
                {ABILITIES.map((ability) => (
                  <Mark
                    key={ability}
                    ability={ability}
                    known={abilities[ability]}
                  />
                ))}
              </ul>
              <Button
                size="sm"
                className="self-start md:self-center"
                aria-label={t("testProvider", { name })}
                disabled={
                  is_blocked ||
                  !worthwhile.length ||
                  shown.some(({ result }) => !result)
                }
                onClick={() => onTest(worthwhile)}
              >
                {t(shown.length ? "testAgain" : "test")}
              </Button>
            </div>
            <div role="status" className="flex flex-col gap-2 empty:hidden">
              {shown.map(({ trial, result }) => (
                <TrialLine key={trial.ability} trial={trial} result={result} />
              ))}
            </div>
          </li>
        );
      })}
    </ul>
  );
}

function Mark({
  ability,
  known: { can, source },
}: {
  ability: Ability;
  known: Known;
}) {
  const { t } = useTranslation(["views/aiProviders"]);
  const Icon = ICONS[ability];
  const State = can === null ? LuCircleHelp : can ? LuCheck : LuX;
  const word = can === null ? "maybe" : can ? "yes" : "no";

  return (
    <li
      data-ability={ability}
      data-can={word}
      title={t(`source.${source}`)}
      className={cn(
        "flex items-center gap-1.5 text-sm",
        can !== true && "text-muted-foreground",
      )}
    >
      <Icon aria-hidden className="size-4 shrink-0" />
      <span className={cn(can === false && "line-through")}>
        {t(`ability.${ability}`)}
      </span>
      <State
        aria-hidden
        className={cn("size-4 shrink-0", can && "text-success")}
      />
      <span className="sr-only">
        {t(`can.${word}`)} {t(`source.${source}`)}
      </span>
    </li>
  );
}
