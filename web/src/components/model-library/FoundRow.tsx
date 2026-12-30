import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuCheck, LuChevronDown, LuExternalLink } from "react-icons/lu";
import { Link } from "react-router-dom";
import useSWR from "swr";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { toMegabytes } from "@/lib/model-library/draft";
import { cn } from "@/lib/utils";
import type {
  FoundModel,
  ModelFile,
  ModelProblem,
  Refusal,
} from "@/types/modelLibrary";
import ProblemText from "./ProblemText";

/** What converting costs at most, see CONVERT_COSTS in frigate/modal_gpu/budget.py. */
const CONVERSION_COSTS = 0.1;
/** What phones can run, in bytes. */
const PHONE_SIZE = 60 * 1024 * 1024;
const MAX_THINGS = 30;

type Details =
  | { success: true; model: FoundModel; files: ModelFile[]; finds: string[] }
  | Refusal;

type FoundRowProps = {
  model: FoundModel;
  /** Whether it's on its way, or here already. */
  state: "new" | "coming" | "here";
  /** Why nothing can be converted right now, null if it can. */
  converterProblem: ModelProblem | null;
  /** Tells why that didn't work, null if it did. */
  onDownload: (file: string) => Promise<ModelProblem | null>;
  renderLogin: (onSaved: () => void) => ReactNode;
};

/** A model on a site, which can be opened to look closer. */
export default function FoundRow({
  model,
  state,
  converterProblem,
  onDownload,
  renderLogin,
}: FoundRowProps) {
  const { t, i18n } = useTranslation(["views/modelLibrary"]);
  const [isOpen, setIsOpen] = useState(false);
  const isUsable = model.formats.length > 0;
  const number = (value: number) => value.toLocaleString(i18n.language);
  const facts = [
    model.author && t("search.by", { author: model.author }),
    model.license ?? t("search.noLicense"),
    model.downloads &&
      t("search.downloads", { number: number(model.downloads) }),
    model.likes &&
      t("search.likes", { count: model.likes, number: number(model.likes) }),
    model.pictures && t("search.pictures", { number: number(model.pictures) }),
  ].filter(Boolean);

  return (
    <li data-found={model.id}>
      <Collapsible open={isOpen} onOpenChange={setIsOpen}>
        <CollapsibleTrigger
          disabled={!isUsable}
          aria-label={t("details.open", { model: model.title })}
          className={cn(
            "-mx-2 flex w-[calc(100%+1rem)] items-start gap-3 rounded-md px-2 py-3 text-left transition-colors duration-150",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-selected",
            isUsable ? "hover:bg-secondary" : "cursor-default",
          )}
        >
          <span className="flex min-w-0 flex-1 flex-col gap-0.5">
            <span
              className={cn(
                "break-words font-medium",
                !isUsable && "text-muted-foreground",
              )}
            >
              {model.title}
            </span>
            <span className="break-words text-sm text-muted-foreground">
              {facts.join(", ")}
            </span>
          </span>
          <span className="flex shrink-0 items-center gap-2 pt-0.5 text-sm text-primary-variant">
            {t(
              !isUsable
                ? "format.none"
                : model.formats.includes("onnx")
                  ? "format.onnx"
                  : "format.convert",
            )}
            {isUsable && (
              <LuChevronDown
                aria-hidden
                className={cn(
                  "size-4 transition-transform duration-200 motion-reduce:transition-none",
                  isOpen && "rotate-180",
                )}
              />
            )}
          </span>
        </CollapsibleTrigger>
        <CollapsibleContent>
          <FoundDetails
            model={model}
            state={state}
            converterProblem={converterProblem}
            onDownload={onDownload}
            renderLogin={renderLogin}
          />
        </CollapsibleContent>
      </Collapsible>
    </li>
  );
}

/** Kaggle has each size of a model in a place of its own, with files of the same name. */
function nameFile(name: string): string {
  const [place, file] = name.split("::");
  return file ? `${place.split("/").at(-2)}/${file}` : name;
}

function FoundDetails({
  model,
  state,
  converterProblem,
  onDownload,
  renderLogin,
}: FoundRowProps) {
  const { t, i18n } = useTranslation(["views/modelLibrary"]);
  const { data, isValidating, mutate } = useSWR<Details>(
    ["model_library/describe", { hub: model.hub, id: model.id }],
    { revalidateOnFocus: false, revalidateIfStale: false },
  );
  const [chosen, setChosen] = useState<string | null>(null);
  const [isStarting, setIsStarting] = useState(false);
  const [problem, setProblem] = useState<ModelProblem | null>(null);

  if (isValidating && !data?.success) {
    return (
      <p
        role="status"
        className="flex items-center gap-2 pb-4 pt-1 text-sm text-muted-foreground"
      >
        <ActivityIndicator size={16} />
        {t("details.loading")}
      </p>
    );
  }

  if (!data || !data.success) {
    return (
      <div className="flex flex-col gap-3 pb-4 pt-1">
        <ProblemText
          problem={data?.problem ?? "unknown"}
          detail={data?.detail}
        />
        {data?.problem === "login" ? (
          renderLogin(() => void mutate())
        ) : (
          <Button className="self-start" onClick={() => void mutate()}>
            {t("retry")}
          </Button>
        )}
      </div>
    );
  }

  const { files, finds } = data;
  const file = files.find(({ name }) => name === chosen) ?? files[0];
  const needsConversion = file && file.format !== "onnx";

  const textOf = ({ name, size }: ModelFile) => {
    const text = /^\d+$/.test(name)
      ? t("details.version", { version: name })
      : nameFile(name);
    return size
      ? `${text}, ${t("details.size", { size: toMegabytes(size, i18n.language) })}`
      : text;
  };

  const start = async () => {
    setIsStarting(true);
    setProblem(await onDownload(file.name));
    setIsStarting(false);
  };

  return (
    <div className="flex max-w-2xl flex-col gap-3 pb-5 pt-1 text-sm">
      {finds.length > 0 && (
        <p className="break-words">
          <span className="font-medium">{t("details.finds")}</span>
          {": "}
          <span className="text-primary-variant">
            {finds.slice(0, MAX_THINGS).join(", ")}
            {finds.length > MAX_THINGS && "…"}
          </span>
        </p>
      )}
      {!file && <p>{t("details.nothing")}</p>}
      {files.length > 1 ? (
        <Select value={file.name} onValueChange={setChosen}>
          <SelectTrigger aria-label={t("details.file")} className="max-w-md">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {files.map((file) => (
              <SelectItem key={file.name} value={file.name}>
                <span className="break-all">{textOf(file)}</span>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      ) : (
        file && (
          <p className="break-words text-muted-foreground">{textOf(file)}</p>
        )
      )}
      {needsConversion &&
        (converterProblem ? (
          <ProblemText problem={converterProblem} />
        ) : (
          <p className="text-pretty text-muted-foreground">
            {t("details.convert", {
              cost: CONVERSION_COSTS.toLocaleString(i18n.language, {
                style: "currency",
                currency: "USD",
              }),
            })}
          </p>
        ))}
      {file && (file.size ?? 0) > PHONE_SIZE && (
        <p className="text-pretty text-muted-foreground">
          {t("details.tooLarge")}
        </p>
      )}
      <p className="text-pretty text-muted-foreground">
        {data.model.license
          ? t("details.license", { license: data.model.license })
          : t("details.noLicense")}
      </p>
      {problem && <ProblemText problem={problem} />}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        {file &&
          (state === "here" ? (
            <p role="status" className="flex h-10 items-center gap-2">
              <LuCheck aria-hidden className="size-4 text-success" />
              {t("details.here")}
            </p>
          ) : (
            <Button
              variant="select"
              className="gap-2"
              disabled={
                state === "coming" ||
                isStarting ||
                (needsConversion && converterProblem !== null)
              }
              onClick={() => void start()}
            >
              {(isStarting || state === "coming") && (
                <ActivityIndicator size={16} />
              )}
              {t(
                state === "coming" ? "details.downloading" : "details.download",
              )}
            </Button>
          ))}
        <Link
          to={model.url}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex min-h-10 items-center gap-2 text-primary-variant underline"
        >
          {t("details.page", { site: t(`site.${model.hub}`) })}
          <LuExternalLink aria-hidden className="size-3 shrink-0" />
        </Link>
      </div>
    </div>
  );
}
