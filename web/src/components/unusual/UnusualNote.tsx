import { useState } from "react";
import axios from "axios";
import { useTranslation } from "react-i18next";
import { LuCheck } from "react-icons/lu";
import { toast } from "sonner";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import { useHabits } from "@/hooks/use-habits";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { useTimeText } from "@/hooks/use-time-text";
import { useUnusualText } from "@/hooks/use-unusual-text";
import { Unusual } from "@/lib/unusual";
import { cn } from "@/lib/utils";
import { REASON_ICONS } from "./reasonIcons";

type UnusualNoteProps = {
  className?: string;
  /** The object's id. */
  id: string;
  unusual: Unusual;
};

/** Explains what's unusual about an object. Admins can say that it's normal. */
export default function UnusualNote({
  className,
  id,
  unusual,
}: UnusualNoteProps) {
  const { t } = useTranslation(["views/events"]);
  const { reasonText, whyText } = useUnusualText();
  const timeText = useTimeText();
  const isAdmin = useIsAdmin();
  const { normal, callNormal, callUnusual } = useHabits();
  const [isBusy, setIsBusy] = useState(false);

  if (!normal) {
    return null;
  }

  const until = normal.get(id);
  const isNormal = until !== undefined;
  const Icon = isNormal ? LuCheck : REASON_ICONS[unusual.reason];

  const change = async () => {
    setIsBusy(true);

    try {
      await (isNormal ? callUnusual(id) : callNormal(id));
    } catch (error) {
      const message =
        (axios.isAxiosError(error) && error.response?.data?.message) ||
        String(error);
      toast.error(t("unusual.normal.failed", { error: message }), {
        position: "top-center",
      });
    } finally {
      setIsBusy(false);
    }
  };

  return (
    <div className={cn("flex flex-wrap items-center gap-3 text-sm", className)}>
      <div className="flex min-w-48 flex-1 items-start gap-2.5">
        <Icon className="mt-0.5 size-4 shrink-0 text-primary" />
        <div className="min-w-0">
          <div className="font-medium text-primary">
            {isNormal ? t("unusual.normal.title") : reasonText(unusual.reason)}
          </div>
          <div className="text-pretty text-muted-foreground">
            {isNormal
              ? t("unusual.normal.description", {
                  date: timeText(until, "date"),
                })
              : whyText(unusual)}
          </div>
        </div>
      </div>
      {isAdmin && (
        <Button
          className="ml-auto h-8 shrink-0 gap-2 text-xs"
          variant="outline"
          size="sm"
          disabled={isBusy}
          onClick={change}
        >
          {isBusy && <ActivityIndicator className="size-4" />}
          {isNormal ? t("unusual.normal.undo") : t("unusual.normal.call")}
        </Button>
      )}
    </div>
  );
}
