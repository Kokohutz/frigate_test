import { useState } from "react";
import { useTranslation } from "react-i18next";
import { LuFolderInput, LuHardDrive, LuTriangleAlert } from "react-icons/lu";
import useSWR from "swr";
import { useRestart } from "@/api/ws";
import RestartDialog from "@/components/overlay/dialog/RestartDialog";
import RecordingPlaceDialog from "@/components/storage/RecordingPlaceDialog";
import { Button } from "@/components/ui/button";
import { useDiskProblemText } from "@/hooks/use-disk-problem-text";
import { RecordingPlaces } from "@/types/recordingPlace";
import { getShortUnitSize } from "@/utils/storageUtil";

/** Says where footage is saved, and lets admins choose another folder. */
export default function RecordingPlace() {
  const { t, i18n } = useTranslation(["views/system"]);
  const getProblemText = useDiskProblemText(true);
  const { data } = useSWR<RecordingPlaces>("recording_place");
  const [isOpen, setIsOpen] = useState(false);
  const [isRestartOpen, setIsRestartOpen] = useState(false);
  const { send: sendRestart } = useRestart();

  if (!data) {
    // the server is older, or still starting
    return null;
  }

  const [current, ...others] = data.places;
  const size = (value: number) => getShortUnitSize(value, i18n.language);
  const problem = data.problem ? getProblemText(data.problem) : null;

  return (
    <section
      aria-label={t("storage.place.title")}
      className="mt-2 flex flex-col gap-3 rounded-lg bg-background_alt p-2.5 md:rounded-2xl"
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex min-w-0 max-w-[70ch] flex-col gap-1">
          <p className="[overflow-wrap:anywhere]">
            {t("storage.place.current")}{" "}
            <span className="font-medium" translate="no">
              {data.path}
            </span>
          </p>
          {current?.space && (
            <p className="text-sm text-muted-foreground">
              {t("storage.place.free", {
                free: size(current.space.free),
                total: size(current.space.total),
              })}
            </p>
          )}
        </div>
        <Button
          className="shrink-0 gap-2 self-start sm:self-center"
          onClick={() => setIsOpen(true)}
        >
          <LuFolderInput aria-hidden className="size-4" />
          {t("storage.place.change")}
        </Button>
      </div>

      {data.needs_restart ? (
        <div
          role="status"
          className="flex flex-col gap-2 text-sm sm:flex-row sm:items-center sm:justify-between"
        >
          <p className="min-w-0 [overflow-wrap:anywhere]">
            {t("storage.place.afterRestart", { path: data.chosen })}
          </p>
          <Button
            size="sm"
            variant="select"
            className="shrink-0 self-start sm:self-center"
            onClick={() => setIsRestartOpen(true)}
          >
            {t("storage.place.restart")}
          </Button>
        </div>
      ) : (
        problem && (
          <div
            role="status"
            className="flex max-w-[70ch] items-start gap-2 text-sm"
          >
            <LuTriangleAlert
              aria-hidden
              className="mt-0.5 size-4 shrink-0 text-danger"
            />
            <div className="min-w-0 [overflow-wrap:anywhere]">
              <p className="text-danger">
                {t("storage.place.problem", {
                  path: data.chosen,
                  problem: problem.title,
                })}
              </p>
              <p className="mt-0.5 text-muted-foreground">
                {problem.help}
                {data.detail && ` (${data.detail})`}
              </p>
            </div>
          </div>
        )
      )}

      {others.some((place) => place.count > 0) && (
        <ul className="flex flex-col gap-1 text-sm text-muted-foreground">
          {others
            .filter((place) => place.count > 0)
            .map((place) => (
              <li key={place.path} className="flex items-start gap-2">
                <LuHardDrive aria-hidden className="mt-0.5 size-4 shrink-0" />
                <span className="min-w-0 [overflow-wrap:anywhere]">
                  {place.is_away
                    ? t("storage.place.earlierAway", {
                        size: size(place.size),
                        path: place.path,
                      })
                    : t("storage.place.earlier", {
                        size: size(place.size),
                        path: place.path,
                      })}
                </span>
              </li>
            ))}
        </ul>
      )}

      <RecordingPlaceDialog
        isOpen={isOpen}
        setIsOpen={setIsOpen}
        places={data}
        onNeedsRestart={() => setIsRestartOpen(true)}
      />
      <RestartDialog
        isOpen={isRestartOpen}
        onClose={() => setIsRestartOpen(false)}
        onRestart={() => sendRestart("restart")}
      />
    </section>
  );
}
