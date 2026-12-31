import { useState } from "react";
import { useTranslation } from "react-i18next";
import useSWR from "swr";
import SwitchWithDescription from "@/components/input/SwitchWithDescription";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useDocDomain } from "@/hooks/use-doc-domain";
import {
  useRecognitionSettings,
  useRecognitionState,
} from "@/hooks/use-recognition";
import type { FrigateConfig } from "@/types/frigateConfig";
import RecognitionProgress from "./RecognitionProgress";

/** Whether people get their names by themselves, how far that is, and what's saved. */
export default function RecognitionPanel() {
  const { t } = useTranslation(["views/people"]);
  const { getLocaleDocUrl } = useDocDomain();
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const state = useRecognitionState();
  const { change, forget } = useRecognitionSettings();
  const [isBusy, setIsBusy] = useState(false);

  if (!state || !config?.people) {
    return (
      <div className="flex flex-col gap-4">
        <Skeleton className="h-14 w-full" />
        <Skeleton className="h-14 w-full" />
      </div>
    );
  }

  const { enabled, name_by_face } = config.people;
  const wait = async (saving: Promise<boolean>) => {
    setIsBusy(true);
    await saving;
    setIsBusy(false);
  };

  return (
    <div className="flex flex-col gap-5 text-sm">
      <SwitchWithDescription
        id="recognize-people"
        label={t("recognition.switch.title")}
        description={
          state.available
            ? t("recognition.switch.description")
            : t("recognition.unavailable")
        }
        checked={enabled}
        // it can always be turned off
        disabled={isBusy || (!state.available && !enabled)}
        onCheckedChange={(enabled) => void wait(change({ enabled }))}
      />
      {enabled && state.available && (
        <>
          <RecognitionProgress state={state} />
          <SwitchWithDescription
            id="name-by-face"
            label={t("recognition.byFace.title")}
            description={t("recognition.byFace.description")}
            checked={name_by_face}
            disabled={isBusy}
            onCheckedChange={(name_by_face) =>
              void wait(change({ name_by_face }))
            }
          />
        </>
      )}
      {!enabled && state.done > 0 && (
        <Leftovers
          count={state.done}
          isBusy={isBusy}
          onForget={() => wait(forget())}
        />
      )}
      <p className="text-pretty text-muted-foreground">
        {t("recognition.how")}{" "}
        <a
          className="rounded-sm text-primary underline underline-offset-4 outline-none focus-visible:ring-2 focus-visible:ring-selected"
          href={getLocaleDocUrl("usage/people#recognize")}
          target="_blank"
          rel="noreferrer"
        >
          {t("recognition.guide")}
        </a>
      </p>
    </div>
  );
}

type LeftoversProps = {
  count: number;
  isBusy: boolean;
  onForget: () => Promise<void>;
};

/** What was learned is still there, and can be deleted. */
function Leftovers({ count, isBusy, onForget }: LeftoversProps) {
  const { t } = useTranslation(["views/people", "common"]);
  const [isAsking, setIsAsking] = useState(false);

  return (
    <div className="flex flex-col gap-3 border-t border-secondary-highlight pt-4">
      <p className="text-pretty">
        {isAsking
          ? t("recognition.forget.question")
          : t("recognition.forget.saved", { count })}
      </p>
      <div className="flex flex-wrap gap-2">
        {isAsking ? (
          <>
            <Button
              size="sm"
              variant="outline"
              autoFocus
              disabled={isBusy}
              onClick={() => setIsAsking(false)}
            >
              {t("button.cancel", { ns: "common" })}
            </Button>
            <Button
              size="sm"
              variant="destructive"
              disabled={isBusy}
              onClick={() => void onForget()}
            >
              {t("button.delete", { ns: "common" })}
            </Button>
          </>
        ) : (
          <Button size="sm" variant="outline" onClick={() => setIsAsking(true)}>
            {t("recognition.forget.button")}
          </Button>
        )}
      </div>
    </div>
  );
}
