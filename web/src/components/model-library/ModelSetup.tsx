import { useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuArrowLeft } from "react-icons/lu";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { type TrialSource, useLibraryTrial } from "@/hooks/use-library-trial";
import {
  type Draft,
  newThings,
  startDraft,
  toConfig,
  toLabel,
} from "@/lib/model-library/draft";
import type { LibraryModel, LibraryModelConfig } from "@/types/modelLibrary";
import ThingChip from "./ThingChip";
import TryOut from "./TryOut";

/** With more than this, there has to be a way to search. */
const MANY_THINGS = 24;

type ModelSetupProps = {
  model: LibraryModel;
  config: LibraryModelConfig | undefined;
  /** What is found without it. */
  known: ReadonlySet<string>;
  cameras: string[];
  cameraText: (camera: string) => string;
  thingText: (label: string) => string;
  onBack: () => void;
  /** Tells whether that has worked. */
  onSave: (config: LibraryModelConfig) => Promise<boolean>;
};

/** Try out a model, and decide what it's used for. */
export default function ModelSetup({
  model,
  config,
  known,
  cameras,
  cameraText,
  thingText,
  onBack,
  onSave,
}: ModelSetupProps) {
  const { t } = useTranslation(["views/modelLibrary"]);
  const [draft, setDraft] = useState<Draft>(() =>
    startDraft(model, known, config),
  );
  const [isForAll, setIsForAll] = useState(draft.cameras.length === 0);
  const [isSaving, setIsSaving] = useState(false);
  const [source, setSource] = useState<TrialSource | null>(() =>
    cameras.length ? { camera: draft.cameras[0] ?? cameras[0] } : null,
  );
  const { trial, problem, retry } = useLibraryTrial(model, source);
  const alertsId = useId();
  const hintId = useId();
  const names = useMemo(
    () => new Map(model.finds.map(({ number, name }) => [number, name])),
    [model],
  );
  const change = (part: Partial<Draft>) =>
    setDraft((draft) => ({ ...draft, ...part }));

  const nameOf = (number: number) => {
    const label = draft.labels[number];
    return label
      ? thingText(label)
      : model.is_named
        ? (names.get(number) ?? String(number))
        : t("setup.thingName", { number });
  };
  const missing = !Object.values(draft.labels).some(Boolean)
    ? t("setup.chooseSomething")
    : !isForAll && !draft.cameras.length
      ? t("setup.chooseCamera")
      : null;

  const save = async () => {
    setIsSaving(true);
    const hasWorked = await onSave(
      toConfig({
        ...draft,
        cameras: isForAll ? [] : draft.cameras,
      }),
    );
    setIsSaving(false);

    if (hasWorked) {
      onBack();
    }
  };

  return (
    <div className="flex max-w-5xl flex-col gap-6">
      <div className="flex flex-col items-start gap-2">
        <Button variant="ghost" className="-ml-3 gap-2 px-3" onClick={onBack}>
          <LuArrowLeft aria-hidden className="size-4" />
          {t("setup.back")}
        </Button>
        <h3 className="max-w-full break-words text-lg font-semibold">
          {model.title}
        </h3>
      </div>
      <div className="grid gap-8 lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]">
        <TryOut
          cameras={cameras}
          cameraText={cameraText}
          source={source}
          onSource={setSource}
          trial={trial}
          problem={problem}
          onRetry={retry}
          minScore={draft.minScore}
          onMinScore={(minScore) => change({ minScore })}
          nameOf={nameOf}
          isWanted={(number) => !!draft.labels[number]}
        />
        <div className="flex min-w-0 flex-col gap-6">
          <Things
            model={model}
            known={known}
            labels={draft.labels}
            thingText={thingText}
            onChange={(labels) => change({ labels })}
          />
          <section className="flex flex-col gap-3">
            <h4 className="font-medium">{t("setup.cameras")}</h4>
            <div
              role="group"
              aria-label={t("setup.cameras")}
              className="flex flex-wrap gap-2"
            >
              <ThingChip
                text={t("setup.allCameras")}
                isOn={isForAll}
                onToggle={() => setIsForAll(!isForAll)}
              />
              {!isForAll &&
                cameras.map((name) => {
                  const isOn = draft.cameras.includes(name);
                  return (
                    <ThingChip
                      key={name}
                      text={cameraText(name)}
                      isOn={isOn}
                      onToggle={() =>
                        change({
                          cameras: isOn
                            ? draft.cameras.filter((other) => other !== name)
                            : [...draft.cameras, name],
                        })
                      }
                    />
                  );
                })}
            </div>
            <p className="text-pretty text-sm text-muted-foreground">
              {t("setup.where")}
            </p>
          </section>
          <div className="flex items-start justify-between gap-4">
            <div className="flex min-w-0 flex-col gap-1">
              <label htmlFor={alertsId} className="text-sm font-medium">
                {t("setup.alerts")}
              </label>
              <p className="text-pretty text-sm text-muted-foreground">
                {t("setup.alertsHint")}
              </p>
            </div>
            <Switch
              id={alertsId}
              checked={draft.alerts}
              onCheckedChange={(alerts) => change({ alerts })}
            />
          </div>
          <div className="flex flex-col items-start gap-2">
            <Button
              variant="select"
              className="gap-2"
              disabled={missing !== null || isSaving}
              aria-describedby={hintId}
              onClick={() => void save()}
            >
              {isSaving && <ActivityIndicator size={16} />}
              {t(config?.enabled ? "setup.save" : "setup.turnOn")}
            </Button>
            <p id={hintId} className="text-sm text-muted-foreground">
              {missing}
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}

type ThingsProps = {
  model: LibraryModel;
  known: ReadonlySet<string>;
  labels: Record<number, string>;
  thingText: (label: string) => string;
  onChange: (labels: Record<number, string>) => void;
};

/** What to look for, out of everything that the model knows. */
function Things({ model, known, labels, thingText, onChange }: ThingsProps) {
  const { t, i18n } = useTranslation(["views/modelLibrary"]);
  const [filter, setFilter] = useState("");
  const things = newThings(model, known);
  const alreadyFound = model.finds.filter(({ label }) => known.has(label));
  const isLong = things.length > MANY_THINGS;
  const chosen = things
    .filter(({ number }) => labels[number])
    .map(({ name }) => name);
  const shown = things.filter(({ name }) =>
    name.toLowerCase().includes(filter.trim().toLowerCase()),
  );

  const set = (number: number, label: string) => {
    const next = { ...labels, [number]: label };

    if (!label) {
      delete next[number];
    }

    onChange(next);
  };

  if (!model.is_named) {
    return (
      <section className="flex flex-col gap-3">
        <h4 className="font-medium">{t("setup.things")}</h4>
        <p className="text-pretty text-sm text-muted-foreground">
          {t("setup.thingsNames")}
        </p>
        <ul className="scrollbar-container -mx-1 flex max-h-80 flex-col gap-2 overflow-y-auto p-1">
          {model.finds.map(({ number }) => (
            <li key={number} className="flex items-center gap-3">
              <label
                htmlFor={`thing-${number}`}
                className="w-20 shrink-0 text-sm tabular-nums"
              >
                {t("setup.thingName", { number })}
              </label>
              <Input
                id={`thing-${number}`}
                className="text-md"
                value={labels[number] ?? ""}
                maxLength={20}
                onChange={({ target }) =>
                  // dashes at the end may be followed by something
                  set(number, target.value.toLowerCase().replace(/\s/g, "_"))
                }
                onBlur={({ target }) => set(number, toLabel(target.value))}
              />
            </li>
          ))}
        </ul>
      </section>
    );
  }

  return (
    <section className="flex flex-col gap-3">
      <div className="flex flex-col gap-1">
        <h4 className="font-medium">{t("setup.things")}</h4>
        <p className="text-pretty text-sm text-muted-foreground">
          {t(things.length ? "setup.thingsNew" : "setup.thingsNone")}
        </p>
      </div>
      {isLong && (
        <div className="flex flex-wrap gap-2">
          <Input
            type="search"
            aria-label={t("setup.filter")}
            placeholder={t("setup.filter")}
            className="text-md min-w-40 flex-1"
            value={filter}
            onChange={({ target }) => setFilter(target.value)}
          />
          <Button
            onClick={() =>
              onChange(
                Object.fromEntries(
                  things.map(({ number, label }) => [number, label]),
                ),
              )
            }
          >
            {t("setup.all")}
          </Button>
          <Button onClick={() => onChange({})}>{t("setup.none")}</Button>
        </div>
      )}
      {things.length > 0 && (
        <div
          role="group"
          aria-label={t("setup.things")}
          className="scrollbar-container -mx-1 flex max-h-72 flex-wrap gap-2 overflow-y-auto p-1"
        >
          {shown.map(({ number, name, label }) => (
            <ThingChip
              key={number}
              text={name}
              isOn={!!labels[number]}
              onToggle={() => set(number, labels[number] ? "" : label)}
            />
          ))}
          {!shown.length && (
            <p className="text-sm text-muted-foreground">
              {t("setup.noMatch")}
            </p>
          )}
        </div>
      )}
      {isLong && (
        <p role="status" className="break-words text-sm">
          {chosen.length
            ? t("setup.chosen", {
                things: new Intl.ListFormat(i18n.language).format(chosen),
              })
            : t("setup.chosenNone")}
        </p>
      )}
      {alreadyFound.length > 0 && things.length > 0 && (
        <p className="text-pretty break-words text-sm text-muted-foreground">
          {t("setup.thingsKnown")}{" "}
          {new Intl.ListFormat(i18n.language).format(
            alreadyFound.map(({ label }) => thingText(label)),
          )}
        </p>
      )}
    </section>
  );
}
