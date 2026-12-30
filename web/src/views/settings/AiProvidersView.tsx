import { type ReactNode, useCallback, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import { useRestart } from "@/api/ws";
import AbilityList from "@/components/ai-providers/AbilityList";
import JobRow from "@/components/ai-providers/JobRow";
import { ConfigSectionTemplate } from "@/components/config-form/sections";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import RestartDialog from "@/components/overlay/dialog/RestartDialog";
import { Button } from "@/components/ui/button";
import DocLink from "@/components/who-detects/DocLink";
import { type SavedJob, useAiProviders } from "@/hooks/use-ai-providers";
import { JOBS } from "@/lib/ai-providers/plan";
import type { FrigateConfig, GenAIRole } from "@/types/frigateConfig";
import type { SettingsPageProps } from "./SingleSectionPage";

/** Whether anything asks for a job yet. */
const isUsed = (config: FrigateConfig, job: GenAIRole): boolean => {
  const cameras = Object.values(config.cameras);

  switch (job) {
    case "descriptions":
      return cameras.some(
        ({ objects, review }) =>
          objects.genai?.enabled || review.genai?.enabled,
      );
    case "embeddings":
      return config.semantic_search?.enabled ?? false;
    case "transcribe":
      return cameras.some(
        ({ audio_transcription }) => audio_transcription?.enabled,
      );
    case "chat":
      return true;
  }
};

const PAGE_OF: Partial<Record<GenAIRole, string>> = {
  descriptions: "globalReview",
  embeddings: "integrationSemanticSearch",
  transcribe: "integrationAudioTranscription",
};

/** Who writes, chats, searches and listens, what they can do, and their settings. */
export default function AiProvidersView({
  setUnsavedChanges,
  onSectionStatusChange,
  pendingDataBySection,
  onPendingDataChange,
  isSavingAll,
  onSectionSavingChange,
}: SettingsPageProps) {
  const { t } = useTranslation(["views/aiProviders", "views/settings"]);
  const { send: sendRestart } = useRestart();
  const [isRestartOpen, setIsRestartOpen] = useState(false);
  const [hints, setHints] = useState({ restart: false, index: false });

  const {
    config,
    providers,
    offers,
    hasFailed,
    reload,
    resultOf,
    run,
    saving,
    assign,
  } = useAiProviders(
    useCallback(
      ({ undo, needsRestart, needsNewIndex }: SavedJob) => {
        setHints(({ restart, index }) => ({
          restart: restart || needsRestart,
          index: index || needsNewIndex,
        }));
        toast.success(t("saved"), {
          action: { label: t("undo"), onClick: undo },
        });
      },
      [t],
    ),
    useCallback(
      (message: string) => toast.error(t("notSaved", { message })),
      [t],
    ),
  );

  const makerName = (provider: string) =>
    t(`maker.${provider}`, { defaultValue: provider });

  const noteOf = (config: FrigateConfig, job: GenAIRole): ReactNode => {
    const page = PAGE_OF[job];
    const isOff = !isUsed(config, job);

    return (
      <>
        {isOff && page && (
          <p className="max-w-prose text-pretty text-sm text-muted-foreground">
            {t(`off.${job}`)}{" "}
            <Link
              to={`/settings?page=${page}`}
              className="text-primary underline underline-offset-4"
            >
              {t("turnOn")}
            </Link>
          </p>
        )}
        {job === "embeddings" && hints.index && !isOff && (
          <p className="max-w-prose text-pretty text-sm">
            {t("newIndex")}{" "}
            <Link
              to={`/settings?page=${page}`}
              className="underline underline-offset-4"
            >
              {t("openSearch")}
            </Link>
          </p>
        )}
      </>
    );
  };

  let jobs: ReactNode;

  if (hasFailed) {
    jobs = (
      <div role="alert" className="flex flex-col items-start gap-3 text-sm">
        <p>{t("loadFailed")}</p>
        <Button size="sm" onClick={() => void reload()}>
          {t("retry")}
        </Button>
      </div>
    );
  } else if (!config || !providers || !offers) {
    jobs = (
      <div className="flex items-center gap-3 py-6 text-sm text-muted-foreground">
        <ActivityIndicator size={20} />
        {t("loading")}
      </div>
    );
  } else if (!providers.length) {
    jobs = (
      <p className="max-w-prose text-pretty text-sm text-muted-foreground">
        {t("empty")}
      </p>
    );
  } else {
    jobs = (
      <>
        <section className="flex flex-col">
          <h3 className="text-base font-semibold">{t("jobs")}</h3>
          <ul className="divide-y divide-secondary-highlight">
            {JOBS.map((job) => (
              <JobRow
                key={job}
                job={job}
                config={config}
                providers={providers}
                offers={offers}
                isSaving={saving === job}
                note={noteOf(config, job)}
                makerName={makerName}
                resultOf={resultOf}
                onAssign={(way) => void assign(job, way)}
                onTest={(trials) => void run(trials)}
              />
            ))}
          </ul>
          {hints.restart && (
            <div className="flex flex-col items-start gap-3 rounded-lg bg-secondary p-4 text-sm">
              <p className="max-w-prose text-pretty">{t("needsRestart")}</p>
              <Button
                size="sm"
                variant="select"
                onClick={() => setIsRestartOpen(true)}
              >
                {t("restart")}
              </Button>
            </div>
          )}
        </section>
        <section className="flex flex-col gap-1">
          <h3 className="text-base font-semibold">{t("abilities")}</h3>
          <p className="max-w-prose text-pretty text-sm text-muted-foreground">
            {t("abilitiesAbout")}
          </p>
          <AbilityList
            providers={providers}
            makerName={makerName}
            resultOf={resultOf}
            onTest={(trials) => void run(trials)}
          />
        </section>
      </>
    );
  }

  return (
    <div className="scrollbar-container size-full overflow-y-auto pb-6 pl-1 pr-3">
      <div className="flex max-w-5xl flex-col gap-10">
        <div className="flex flex-col items-start gap-2">
          <p className="max-w-prose text-pretty text-sm text-muted-foreground">
            {t("description")}
          </p>
          <DocLink path="configuration/genai/genai_providers" />
        </div>
        {jobs}
        <section className="flex flex-col gap-4">
          <h3 className="text-base font-semibold">{t("setUp")}</h3>
          <ConfigSectionTemplate
            sectionKey="genai"
            level="global"
            showTitle={false}
            showOverrideIndicator={false}
            onSave={() => {
              setUnsavedChanges?.(false);
              void reload();
            }}
            pendingDataBySection={pendingDataBySection}
            onPendingDataChange={onPendingDataChange}
            onStatusChange={(status) =>
              onSectionStatusChange?.("genai", "global", status)
            }
            isSavingAll={isSavingAll}
            onSavingChange={onSectionSavingChange}
          />
        </section>
      </div>
      <RestartDialog
        isOpen={isRestartOpen}
        onClose={() => setIsRestartOpen(false)}
        onRestart={() => sendRestart("restart")}
      />
    </div>
  );
}
