import { useState } from "react";
import { useTranslation } from "react-i18next";
import useSWR from "swr";
import SwitchWithDescription from "@/components/input/SwitchWithDescription";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useDocDomain } from "@/hooks/use-doc-domain";
import { usePlatesSettings, usePlatesState } from "@/hooks/use-plates";
import { looksForVehicles } from "@/lib/plates";
import type { FrigateConfig } from "@/types/frigateConfig";
import PlatesProgress from "./PlatesProgress";

/** Whether plates are read, how far that is, and what's saved. */
export default function PlatesPanel() {
  const { t } = useTranslation(["views/plates"]);
  const { getLocaleDocUrl } = useDocDomain();
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const state = usePlatesState();
  const { turn, forget } = usePlatesSettings();
  const [isBusy, setIsBusy] = useState(false);

  if (!state || !config) {
    return (
      <div className="flex flex-col gap-4">
        <Skeleton className="h-14 w-full" />
        <Skeleton className="h-14 w-full" />
      </div>
    );
  }

  const { enabled, available } = state;
  const wait = async (saving: Promise<boolean>) => {
    setIsBusy(true);
    await saving;
    setIsBusy(false);
  };

  return (
    <div className="flex flex-col gap-5 text-sm">
      <SwitchWithDescription
        id="read-plates"
        label={t("switch.title")}
        description={available ? t("switch.description") : t("unavailable")}
        checked={enabled}
        // it can always be turned off
        disabled={isBusy || (!available && !enabled)}
        onCheckedChange={(isOn) => void wait(turn(isOn))}
      />
      {available && !enabled && !looksForVehicles(config) && (
        <p className="text-pretty">{t("vehicles")}</p>
      )}
      {enabled && available && <PlatesProgress state={state} />}
      {!enabled && (
        <Leftovers isBusy={isBusy} onForget={() => wait(forget())} />
      )}
      <p className="text-pretty text-muted-foreground">
        {t("how")}{" "}
        <a
          className="rounded-sm text-primary underline underline-offset-4 outline-none focus-visible:ring-2 focus-visible:ring-selected"
          href={getLocaleDocUrl("usage/plates")}
          target="_blank"
          rel="noreferrer"
        >
          {t("guide")}
        </a>
      </p>
    </div>
  );
}

type LeftoversProps = { isBusy: boolean; onForget: () => Promise<void> };

/** Pictures of plates are still there after it was turned off, and can be deleted. */
function Leftovers({ isBusy, onForget }: LeftoversProps) {
  const { t } = useTranslation(["views/plates", "common"]);
  const [isAsking, setIsAsking] = useState(false);
  const { data: some } = useSWR<unknown[]>(["plates/sightings", { limit: 1 }]);

  if (!some?.length) {
    return null;
  }

  return (
    <div className="flex flex-col gap-3 border-t border-secondary-highlight pt-4">
      <p className="text-pretty">
        {isAsking ? t("forget.question") : t("forget.text")}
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
              onClick={() => void onForget().then(() => setIsAsking(false))}
            >
              {t("button.delete", { ns: "common" })}
            </Button>
          </>
        ) : (
          <Button size="sm" variant="outline" onClick={() => setIsAsking(true)}>
            {t("forget.button")}
          </Button>
        )}
      </div>
    </div>
  );
}
