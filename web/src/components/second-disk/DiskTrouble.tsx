import { useState } from "react";
import { useTranslation } from "react-i18next";
import { FaTriangleExclamation } from "react-icons/fa6";
import { LuExternalLink } from "react-icons/lu";
import { Link } from "react-router-dom";
import { toast } from "sonner";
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
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button, buttonVariants } from "@/components/ui/button";
import { useDiskProblemText } from "@/hooks/use-disk-problem-text";
import { useDocDomain } from "@/hooks/use-doc-domain";
import { useSecondDisk } from "@/hooks/use-second-disk";
import { useTimeText } from "@/hooks/use-time-text";
import { DiskProblem, SecondDiskStatus } from "@/types/secondDisk";
import { getErrorMessage } from "@/utils/errorUtil";
import { getShortUnitSize } from "@/utils/storageUtil";

type Act = ReturnType<typeof useSecondDisk>["act"];

type DiskTroubleProps = {
  disks: SecondDiskStatus;
  problem: DiskProblem;
  act: Act;
};

/** Only another folder helps with these. */
const WRONG_FOLDER: DiskProblem[] = ["unset", "invalid", "own_folder"];

/** What's wrong with the second disk, what that means, and what can be done. */
export default function DiskTrouble({ disks, problem, act }: DiskTroubleProps) {
  const { t, i18n } = useTranslation(["views/settings", "common"]);
  const { getLocaleDocUrl } = useDocDomain();
  const getText = useDiskProblemText();
  const timeText = useTimeText();
  const [waitingFor, setWaitingFor] = useState<Parameters<Act>[0] | null>(null);
  // the folder is fine, but it's not the disk from before
  const isOther = problem === "missing" && disks.is_usable;
  const { title, help } = isOther
    ? {
        title: t("secondDisk.problem.other.title"),
        help: t("secondDisk.problem.other.help"),
      }
    : getText(problem);
  const lost = disks.is_lost && disks.second?.count ? disks.second : null;
  const lostSize = getShortUnitSize(lost?.size ?? 0, i18n.language);
  const [from, to] = [lost?.oldest ?? 0, lost?.newest ?? 0].map((time) =>
    timeText(time, "date"),
  );
  const lostDays = from === to ? from : t("secondDisk.fromTo", { from, to });

  const run = async (action: Parameters<Act>[0]) => {
    setWaitingFor(action);

    try {
      await act(action);
    } catch (error) {
      toast.error(
        t("secondDisk.actionFailed", { error: getErrorMessage(error) }),
        { position: "top-center" },
      );
    } finally {
      setWaitingFor(null);
    }
  };

  return (
    <div className="flex max-w-prose flex-col gap-3">
      <div role="status" className="flex items-start gap-2">
        <FaTriangleExclamation
          aria-hidden
          className="mt-0.5 size-4 shrink-0 text-yellow-500"
        />
        <div className="flex min-w-0 flex-col gap-1.5">
          <p className="font-medium">{title}</p>
          <p className="text-pretty text-muted-foreground">
            {help}
            {disks.detail && (
              <> {t("secondDisk.detail", { detail: disks.detail })}</>
            )}
          </p>
          {lost && (
            <p className="text-pretty">
              {t("secondDisk.lost", { days: lostDays, size: lostSize })}
            </p>
          )}
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 pl-6">
        {!WRONG_FOLDER.includes(problem) && (
          <Button
            size="sm"
            variant="outline"
            disabled={waitingFor !== null}
            onClick={() => run("look")}
          >
            {waitingFor === "look" && (
              <ActivityIndicator className="mr-2 size-4" size={16} />
            )}
            {t("secondDisk.checkAgain")}
          </Button>
        )}
        {problem === "foreign" && (
          <Confirm
            button={t("secondDisk.takeOver.button")}
            title={t("secondDisk.takeOver.title")}
            description={t("secondDisk.takeOver.description")}
            confirm={t("secondDisk.takeOver.confirm")}
            isWaiting={waitingFor !== null}
            onConfirm={() => run("take_over")}
          />
        )}
        {lost && (
          <Confirm
            button={t("secondDisk.giveUp.button")}
            title={t("secondDisk.giveUp.title")}
            description={t("secondDisk.giveUp.description", {
              days: lostDays,
              size: lostSize,
            })}
            confirm={t("secondDisk.giveUp.confirm")}
            isWaiting={waitingFor !== null}
            onConfirm={() => run("forget")}
          />
        )}
        <Link
          to={getLocaleDocUrl("configuration/second_disk#problems")}
          target="_blank"
          rel="noopener noreferrer"
          className="text-xs text-primary-variant"
        >
          {t("readTheDocumentation", { ns: "common" })}
          <LuExternalLink className="ml-2 inline-flex size-3" />
        </Link>
      </div>
    </div>
  );
}

type ConfirmProps = {
  button: string;
  title: string;
  description: string;
  confirm: string;
  isWaiting: boolean;
  onConfirm: () => void;
};

/** A button for something that can't be undone. */
function Confirm({
  button,
  title,
  description,
  confirm,
  isWaiting,
  onConfirm,
}: ConfirmProps) {
  const { t } = useTranslation(["common"]);

  return (
    <AlertDialog>
      <AlertDialogTrigger asChild>
        <Button size="sm" variant="ghost" disabled={isWaiting}>
          {button}
        </Button>
      </AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription>{description}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>{t("button.cancel")}</AlertDialogCancel>
          <AlertDialogAction
            className={buttonVariants({ variant: "destructive" })}
            onClick={onConfirm}
          >
            {confirm}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
