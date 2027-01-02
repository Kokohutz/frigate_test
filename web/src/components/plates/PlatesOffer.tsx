import { useState } from "react";
import { useTranslation } from "react-i18next";
import useSWR from "swr";
import { Button } from "@/components/ui/button";
import { usePlatesSettings } from "@/hooks/use-plates";
import { looksForVehicles } from "@/lib/plates";
import type { FrigateConfig } from "@/types/frigateConfig";

/** Says what reading plates is good for, as long as it's off. */
export default function PlatesOffer() {
  const { t } = useTranslation(["views/plates"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const { turn } = usePlatesSettings();
  const [isBusy, setIsBusy] = useState(false);

  const turnOn = async () => {
    setIsBusy(true);
    await turn(true);
    setIsBusy(false);
  };

  return (
    <section
      className="mb-4 flex flex-wrap items-center gap-x-6 gap-y-3 rounded-lg bg-secondary p-4"
      aria-labelledby="plates-offer"
    >
      <div className="min-w-0 flex-1 basis-64">
        <h3 id="plates-offer" className="text-balance font-medium text-primary">
          {t("offer.title")}
        </h3>
        <p className="max-w-prose text-pretty text-sm text-secondary-foreground">
          {t("offer.text")}
          {config && !looksForVehicles(config) && ` ${t("vehicles")}`}
        </p>
      </div>
      <Button
        size="sm"
        variant="select"
        disabled={isBusy || !config}
        onClick={() => void turnOn()}
      >
        {t("offer.start")}
      </Button>
    </section>
  );
}
