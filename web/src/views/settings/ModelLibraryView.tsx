import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuInfo, LuUpload } from "react-icons/lu";
import { toast } from "sonner";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import FileDrop from "@/components/model-library/FileDrop";
import FoundRow from "@/components/model-library/FoundRow";
import JobRow, { Running } from "@/components/model-library/JobRow";
import LoginForm from "@/components/model-library/LoginForm";
import ModelRow from "@/components/model-library/ModelRow";
import ModelSearch from "@/components/model-library/ModelSearch";
import ModelSetup from "@/components/model-library/ModelSetup";
import ProblemText from "@/components/model-library/ProblemText";
import DocLink from "@/components/who-detects/DocLink";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { resolveCameraName } from "@/hooks/use-camera-friendly-name";
import { isOver, useModelLibrary } from "@/hooks/use-model-library";
import type { FoundModel, ModelProblem, ModelSite } from "@/types/modelLibrary";
import { isReplayCamera } from "@/utils/cameraUtil";
import { getTranslatedLabel } from "@/utils/i18n";
import { cn } from "@/lib/utils";

/** Models from the internet: find them, try them, and let them look at cameras. */
export default function ModelLibraryView() {
  const { t } = useTranslation(["views/modelLibrary", "objects"]);
  const [opened, setOpened] = useState<string | null>(null);
  const [uploadProblem, setUploadProblem] = useState<ModelProblem | null>(null);
  const page = useRef<HTMLDivElement>(null);
  const library = useModelLibrary({
    onSaved: useCallback(
      (undo: () => void) =>
        toast.success(t("toast.saved"), {
          action: { label: t("toast.undo"), onClick: undo },
        }),
      [t],
    ),
    onError: useCallback(
      (message: string) => toast.error(t("toast.failed", { message })),
      [t],
    ),
  });
  const { config, status, sent } = library;

  useEffect(() => {
    document.title = t("documentTitle");
  }, [t]);

  const open = useCallback((model: string | null) => {
    toast.dismiss(`ready ${model}`);
    setOpened(model);
    page.current?.scrollTo({ top: 0 });
  }, []);

  // tell when one is ready that was on its way when this page was looked at
  const running = useRef(new Set<string>());

  useEffect(() => {
    for (const job of status?.jobs ?? []) {
      if (!isOver(job)) {
        running.current.add(job.id);
      } else if (running.current.delete(job.id) && job.model) {
        const { model } = job;
        toast.success(t("job.ready", { model: job.title }), {
          id: `ready ${model}`,
          action: { label: t("job.readyAction"), onClick: () => open(model) },
        });
      }
    }
  }, [status, open, t]);

  const cameras = useMemo(
    () =>
      Object.values(config?.cameras ?? {})
        .filter(({ enabled, name }) => enabled && !isReplayCamera(name))
        .sort((a, b) => a.ui.order - b.ui.order)
        .map(({ name }) => name),
    [config],
  );

  if (library.hasFailed) {
    return (
      <div role="alert" className="flex flex-col items-start gap-3 p-2 text-sm">
        <p>{t("loadFailed")}</p>
        <Button onClick={() => void library.reload()}>{t("retry")}</Button>
      </div>
    );
  }

  if (!config || !status) {
    return (
      <div className="flex justify-center py-16">
        <ActivityIndicator />
      </div>
    );
  }

  const cameraText = (name: string) => resolveCameraName(config, name);
  const used = config.model_library?.models ?? {};
  const model = status.models.find(({ id }) => id === opened);
  // once a model is here, it's in the list itself
  const jobs = status.jobs.filter(({ step }) => step !== "done");
  const isEmpty = !status.models.length && !jobs.length && !sent;

  const renderLogin = (
    site: ModelSite,
    onSaved: () => void,
    isOptional?: boolean,
  ) => (
    <LoginForm
      site={site}
      isOptional={isOptional}
      save={library.saveLogin}
      onSaved={onSaved}
    />
  );

  const stateOf = ({ hub, id }: FoundModel) =>
    jobs.some(
      (job) => job.source === hub && job.source_id === id && !isOver(job),
    )
      ? ("coming" as const)
      : status.models.some(
            ({ source, source_id }) => source === hub && source_id === id,
          )
        ? ("here" as const)
        : ("new" as const);

  const upload = async (file: File) => {
    setUploadProblem(null);
    setUploadProblem(await library.upload(file));
  };

  return (
    <div
      ref={page}
      className="scrollbar-container size-full overflow-y-auto pb-10 pl-1 pr-3"
    >
      {model ? (
        <ModelSetup
          key={model.id}
          model={model}
          config={used[model.id]}
          known={library.known}
          cameras={cameras}
          cameraText={cameraText}
          thingText={getTranslatedLabel}
          onBack={() => open(null)}
          onSave={(next) => library.use(model.id, next)}
        />
      ) : (
        <div className="flex max-w-4xl flex-col gap-10">
          <section className="flex flex-col gap-1">
            <h3 className="text-base font-semibold">{t("mine.title")}</h3>
            {isEmpty ? (
              <p className="max-w-prose text-pretty text-sm text-muted-foreground">
                {t("mine.empty")}
              </p>
            ) : (
              <ul className="divide-y divide-secondary-highlight">
                {sent && (
                  <li className="py-4">
                    <Running
                      text={t("job.upload", { file: sent.name })}
                      name={sent.name}
                      share={sent.share}
                    />
                  </li>
                )}
                {jobs.map((job) => {
                  const { id, source, source_id, file } = job;
                  const retry =
                    source === "upload"
                      ? null
                      : () => {
                          void library.cancel(id);
                          void library.download(
                            { hub: source, id: source_id },
                            file,
                          );
                        };

                  return (
                    <JobRow
                      key={id}
                      job={job}
                      onCancel={() => void library.cancel(id)}
                      onRetry={retry}
                      login={source !== "upload" && renderLogin(source, retry!)}
                    />
                  );
                })}
                {status.models.map((model) => (
                  <ModelRow
                    key={model.id}
                    model={model}
                    config={used[model.id]}
                    cameraText={cameraText}
                    thingText={getTranslatedLabel}
                    helpers={status.helpers[model.id]}
                    onOpen={() => open(model.id)}
                    onTurn={(isOn) => void library.turn(model.id, isOn)}
                    onRemove={async () => {
                      if (await library.remove(model.id)) {
                        toast.success(
                          t("removal.done", { model: model.title }),
                        );
                      }
                    }}
                  />
                ))}
              </ul>
            )}
          </section>
          {status.is_blocked ? (
            <Alert>
              <LuInfo className="size-4" />
              <AlertTitle>{t("blocked.title")}</AlertTitle>
              <AlertDescription>{t("blocked.description")}</AlertDescription>
            </Alert>
          ) : (
            <ModelSearch
              hasLogin={{
                huggingface: status.sites.huggingface.has_login,
                kaggle: status.sites.kaggle.has_login,
                roboflow: status.sites.roboflow.has_login,
              }}
              renderLogin={renderLogin}
              renderModel={(found) => (
                <FoundRow
                  key={`${found.hub} ${found.id}`}
                  model={found}
                  state={stateOf(found)}
                  converterProblem={status.converter_problem}
                  onDownload={(file) => library.download(found, file)}
                  renderLogin={(onSaved) => renderLogin(found.hub, onSaved)}
                />
              )}
            />
          )}
          <section className="flex flex-col gap-3">
            <h3 className="text-base font-semibold">{t("upload.title")}</h3>
            <FileDrop
              accept=".onnx,.pt"
              onFile={(file) => void upload(file)}
              className="max-w-2xl"
            >
              {(choose, isOver) => (
                <div
                  className={cn(
                    "flex flex-wrap items-center justify-between gap-3 rounded-lg border-2 border-dashed p-4 transition-colors duration-150",
                    isOver
                      ? "border-selected bg-selected/10"
                      : "border-secondary-highlight",
                  )}
                >
                  <p className="text-pretty text-sm text-muted-foreground">
                    {t("upload.description")}
                  </p>
                  <Button
                    className="gap-2"
                    disabled={sent !== null}
                    onClick={choose}
                  >
                    <LuUpload aria-hidden className="size-4" />
                    {t("upload.button")}
                  </Button>
                </div>
              )}
            </FileDrop>
            {uploadProblem && <ProblemText problem={uploadProblem} />}
          </section>
          <DocLink path="configuration/model_library" />
        </div>
      )}
    </div>
  );
}
