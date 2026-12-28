import { FormEvent, ReactNode, useId, useState } from "react";
import axios from "axios";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import { mutate } from "swr";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import FolderAnswer from "@/components/storage/FolderAnswer";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { useDocDomain } from "@/hooks/use-doc-domain";
import { RecordingPlaces } from "@/types/recordingPlace";
import { DiskSpace } from "@/types/secondDisk";
import { getShortUnitSize } from "@/utils/storageUtil";

/** Stands for a folder that somebody types. */
const OTHER = "";

type RecordingPlaceDialogProps = {
  isOpen: boolean;
  setIsOpen: (isOpen: boolean) => void;
  places: RecordingPlaces;
  /** Is called after another folder was saved. */
  onNeedsRestart: () => void;
};

/** Where footage is saved: in the standard folder, on another disk, or elsewhere. */
export default function RecordingPlaceDialog(props: RecordingPlaceDialogProps) {
  const { t } = useTranslation(["views/system"]);

  return (
    <Dialog open={props.isOpen} onOpenChange={props.setIsOpen}>
      <DialogContent className="scrollbar-container max-h-[90dvh] overflow-y-auto sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{t("storage.place.title")}</DialogTitle>
          <DialogDescription>
            {t("storage.place.description")}
          </DialogDescription>
        </DialogHeader>
        {/* begins with the current settings every time */}
        <PlaceForm {...props} />
      </DialogContent>
    </Dialog>
  );
}

function PlaceForm({
  setIsOpen,
  places,
  onNeedsRestart,
}: RecordingPlaceDialogProps) {
  const { t } = useTranslation(["views/system"]);
  const { getLocaleDocUrl } = useDocDomain();
  const id = useId();
  const standard = places.standard_path;
  const isListed =
    places.chosen === standard ||
    places.disks.some((disk) => disk.path === places.chosen);

  const [choice, setChoice] = useState(isListed ? places.chosen : OTHER);
  const [typed, setTyped] = useState(isListed ? "" : places.chosen);
  const [good, setGood] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);

  const path = choice === OTHER ? typed.trim() : choice;
  // the standard folder is always there, so that one needs no check
  const isUsable = path === standard || (!!path && good === path);
  const isChanged = path !== places.chosen;
  const standardSpace = places.places.find(
    (place) => place.path === standard,
  )?.space;

  const save = async (event: FormEvent) => {
    event.preventDefault();

    if (!isUsable || !isChanged || isSaving) {
      return;
    }

    setIsSaving(true);

    try {
      await axios.put("config/set", {
        requires_restart: 1,
        // an empty text removes it
        config_data: { record: { path: path === standard ? "" : path } },
      });
      const [updated] = await Promise.all([
        mutate<RecordingPlaces>("recording_place"),
        mutate("config"),
      ]);
      toast.success(t("storage.place.saved"), { position: "top-center" });
      setIsOpen(false);

      if (updated?.needs_restart ?? true) {
        onNeedsRestart();
      }
    } catch (error) {
      const message = axios.isAxiosError(error)
        ? error.response?.data?.message || error.message
        : String(error);
      toast.error(t("storage.place.failed", { message }), {
        position: "top-center",
      });
      setIsSaving(false);
    }
  };

  return (
    <form className="flex flex-col gap-5" onSubmit={save} noValidate>
      <RadioGroup
        aria-label={t("storage.place.title")}
        value={choice}
        onValueChange={setChoice}
        className="gap-1"
      >
        <Choice
          id={`${id}-standard`}
          value={standard}
          path={standard}
          space={standardSpace}
        >
          {t("storage.place.standard")}
        </Choice>
        {places.disks.map((disk, index) => (
          <Choice
            key={disk.path}
            id={`${id}-disk-${index}`}
            value={disk.path}
            path={disk.path}
            space={disk.space}
          >
            {t("storage.place.disk")}
          </Choice>
        ))}
        <Choice id={`${id}-other`} value={OTHER}>
          {t("storage.place.other")}
        </Choice>
        {choice === OTHER && (
          <div className="pl-6">
            <Input
              aria-label={t("storage.place.other")}
              aria-describedby={`${id}-other-hint`}
              type="text"
              value={typed}
              placeholder="/media/disk2"
              spellCheck={false}
              autoCapitalize="none"
              autoComplete="off"
              autoFocus={!isListed || undefined}
              onChange={(event) => setTyped(event.target.value)}
            />
            <p
              id={`${id}-other-hint`}
              className="mt-1.5 text-xs text-muted-foreground"
            >
              {t("storage.place.otherHint")}
            </p>
          </div>
        )}
      </RadioGroup>

      <div role="status" className="empty:hidden">
        {path && path !== standard && (
          <FolderAnswer
            url="recording_place/check"
            path={path}
            onGood={setGood}
          />
        )}
      </div>

      <div className="flex flex-col gap-1.5 text-sm text-muted-foreground">
        <p>{t("storage.place.stays")}</p>
        <p>
          {t("storage.place.noDisk")}{" "}
          <Link
            to={getLocaleDocUrl("configuration/storage_location")}
            target="_blank"
            rel="noopener noreferrer"
            className="text-primary-variant underline underline-offset-4 hover:text-primary"
          >
            {t("storage.place.howTo")}
          </Link>
        </p>
      </div>

      <DialogFooter className="gap-2 sm:space-x-0">
        <Button type="button" onClick={() => setIsOpen(false)}>
          {t("button.cancel", { ns: "common" })}
        </Button>
        <Button
          type="submit"
          variant="select"
          disabled={!isUsable || !isChanged || isSaving}
        >
          {isSaving && <ActivityIndicator className="mr-2 size-4" size={16} />}
          {t("storage.place.save")}
        </Button>
      </DialogFooter>
    </form>
  );
}

type ChoiceProps = {
  id: string;
  value: string;
  path?: string;
  space?: DiskSpace | null;
  children: ReactNode;
};

/** One of the folders, with what's free there. */
function Choice({ id, value, path, space, children }: ChoiceProps) {
  const { t, i18n } = useTranslation(["views/system"]);
  const size = (value: number) => getShortUnitSize(value, i18n.language);

  return (
    <div className="flex items-start gap-2 py-2">
      <RadioGroupItem
        id={id}
        value={value}
        className="mt-px shrink-0 border-primary-variant text-selected data-[state=checked]:border-selected"
      />
      <Label
        htmlFor={id}
        className="flex min-w-0 flex-1 cursor-pointer flex-col gap-1 leading-snug"
      >
        {children}
        {path && (
          <span className="text-xs font-normal text-muted-foreground [overflow-wrap:anywhere]">
            <span translate="no">{path}</span>
            {space && (
              <>
                {" · "}
                {t("storage.place.free", {
                  free: size(space.free),
                  total: size(space.total),
                })}
              </>
            )}
          </span>
        )}
      </Label>
    </div>
  );
}
