import { useState } from "react";
import { useTranslation } from "react-i18next";
import { LuTrash2, LuTriangleAlert } from "react-icons/lu";
import { Link } from "react-router-dom";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button, buttonVariants } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { toMegabytes } from "@/lib/model-library/draft";
import type { LibraryModel, LibraryModelConfig } from "@/types/modelLibrary";

const MAX_NAMED = 4;

type ModelRowProps = {
  model: LibraryModel;
  /** Undefined as long as it isn't in use. */
  config: LibraryModelConfig | undefined;
  cameraText: (camera: string) => string;
  thingText: (label: string) => string;
  /** How many devices can run it right now, undefined if nobody needs that. */
  helpers: number | undefined;
  onOpen: () => void;
  onTurn: (isOn: boolean) => void;
  onRemove: () => Promise<void>;
};

/** A model that is here, and what it does. */
export default function ModelRow({
  model,
  config,
  cameraText,
  thingText,
  helpers,
  onOpen,
  onTurn,
  onRemove,
}: ModelRowProps) {
  const { t, i18n } = useTranslation(["views/modelLibrary"]);
  const [isAsking, setIsAsking] = useState(false);
  const [isBusy, setIsBusy] = useState(false);
  const { title } = model;
  // what it looks for is more interesting than everything that it could find
  const labels = config
    ? [...new Set(config.things.map(({ label }) => label))].map(thingText)
    : model.finds.map(({ name }) => name);
  const isOn = config?.enabled ?? false;

  const describeThings = () => {
    if (!config && !model.is_named) {
      return t("mine.findsUnnamed", { count: labels.length });
    }

    const rest = labels.length - MAX_NAMED;
    return rest > 0
      ? t("mine.findsMore", {
          count: rest,
          things: labels.slice(0, MAX_NAMED).join(", "),
        })
      : t("mine.finds", {
          things: new Intl.ListFormat(i18n.language).format(labels),
        });
  };

  const describeUse = () => {
    if (!config) {
      return t("mine.unused");
    }

    if (!isOn) {
      return t("mine.off");
    }

    const { cameras } = config;
    return cameras.length
      ? t("mine.cameras", {
          count: cameras.length,
          cameras: cameraText(cameras[0]),
        })
      : t("mine.allCameras");
  };

  return (
    <li data-model={model.id} className="flex flex-col gap-3 py-4">
      <div className="flex items-start justify-between gap-4">
        <div className="flex min-w-0 flex-col gap-0.5">
          <h4 className="break-words font-medium">{title}</h4>
          <p className="break-words text-sm text-primary-variant">
            {describeThings()}
          </p>
          <p className="text-sm text-muted-foreground">
            {t("mine.about", {
              site: t(`site.${model.source}`),
              size: toMegabytes(model.size, i18n.language),
            })}
            {". "}
            {describeUse()}
          </p>
        </div>
        {config && (
          <Switch
            className="mt-0.5"
            aria-label={t("mine.turn", { model: title })}
            checked={isOn}
            onCheckedChange={onTurn}
          />
        )}
      </div>
      {isOn && helpers === 0 && (
        <p role="status" className="flex gap-2 text-sm">
          <LuTriangleAlert
            aria-hidden
            className="mt-0.5 size-4 shrink-0 text-orange-500"
          />
          <span className="text-pretty">{t("mine.nobody")}</span>
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button variant={config ? "default" : "select"} onClick={onOpen}>
          {t(config ? "mine.change" : "mine.setUp")}
        </Button>
        {config && (
          <Link
            to={`/explore?labels=${config.things.map(({ label }) => label).join(",")}`}
            className={buttonVariants({ variant: "ghost" })}
          >
            {t("mine.results")}
          </Link>
        )}
        <Button
          variant="ghost"
          size="icon"
          aria-label={t("mine.remove", { model: title })}
          disabled={isBusy}
          onClick={() => setIsAsking(true)}
        >
          {isBusy ? (
            <ActivityIndicator size={16} />
          ) : (
            <LuTrash2 className="size-4" />
          )}
        </Button>
      </div>
      <AlertDialog open={isAsking} onOpenChange={setIsAsking}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {t("removal.title", { model: title })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {t("removal.description")}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t("removal.cancel")}</AlertDialogCancel>
            <AlertDialogAction
              className={buttonVariants({ variant: "destructive" })}
              onClick={() => {
                setIsBusy(true);
                void onRemove().finally(() => setIsBusy(false));
              }}
            >
              {t("removal.confirm")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </li>
  );
}
