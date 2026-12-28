import axios from "axios";
import { useTranslation } from "react-i18next";
import { LuCircleAlert, LuWaves } from "react-icons/lu";
import { toast } from "sonner";
import { DropdownMenuItem } from "@/components/ui/dropdown-menu";
import { useSmoothCopies } from "@/hooks/use-smooth-copies";
import { getErrorMessage } from "@/utils/errorUtil";
import { isSmoothCopy } from "@/utils/exportUtil";

type SmoothCopyProps = {
  id: string;
};

/** Asks for a copy with 60 pictures per second, or takes that back. */
export function SmoothCopyMenuItem({
  id,
  hasCopy,
}: SmoothCopyProps & { hasCopy: boolean }) {
  const { t } = useTranslation(["views/exports"]);
  const { data, mutate } = useSmoothCopies();
  const copy = data?.clips[id];
  const isWaiting = copy?.status === "waiting";

  if (!data?.available || hasCopy || isSmoothCopy(id)) {
    return null;
  }

  const ask = async () => {
    try {
      if (isWaiting) {
        await axios.delete(`modal/clips/${id}`);
      } else {
        await axios.post(`modal/clips/${id}`);
        toast.success(t("smoothCopy.asked"), { position: "top-center" });
      }
    } catch (error) {
      toast.error(getErrorMessage(error), { position: "top-center" });
    }

    await mutate();
  };

  return (
    <DropdownMenuItem
      className="cursor-pointer"
      disabled={typeof copy?.progress === "number"}
      onClick={(e) => {
        e.stopPropagation();
        ask();
      }}
    >
      {isWaiting ? t("smoothCopy.cancel") : t("smoothCopy.make")}
    </DropdownMenuItem>
  );
}

/** Tells that this is such a copy, or how far the one of this export is. */
export function SmoothCopyBadge({ id }: SmoothCopyProps) {
  const { t, i18n } = useTranslation(["views/exports"]);
  const { data } = useSmoothCopies();
  const copy = data?.clips[id];
  let text: string;

  if (isSmoothCopy(id)) {
    text = t("smoothCopy.badge");
  } else if (!copy) {
    return null;
  } else if (copy.status === "failed") {
    switch (copy.problem) {
      case "too_long":
        text = t("smoothCopy.problem.too_long");
        break;
      case "unusable":
        text = t("smoothCopy.problem.unusable");
        break;
      default:
        text = t("smoothCopy.problem.failed");
    }
  } else if (copy.progress !== null) {
    text = t("smoothCopy.running", {
      share: copy.progress.toLocaleString(i18n.language, {
        style: "percent",
        maximumFractionDigits: 0,
      }),
    });
  } else {
    text = t("smoothCopy.waiting");
  }

  const Icon = copy?.status === "failed" ? LuCircleAlert : LuWaves;

  return (
    <div
      className="-ml-1 flex max-w-full items-center gap-1.5 rounded-lg bg-black/60 px-2 py-1 text-xs tabular-nums text-white"
      title={text}
      data-testid="smooth-copy"
    >
      <Icon className="size-3.5 shrink-0" aria-hidden />
      <span className="truncate">{text}</span>
    </div>
  );
}
