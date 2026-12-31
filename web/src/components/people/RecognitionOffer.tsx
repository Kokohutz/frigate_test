import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import {
  useRecognitionSettings,
  useRecognitionState,
} from "@/hooks/use-recognition";
import { useUserPersistence } from "@/hooks/use-user-persistence";

/** Tells once that people can get their names by themselves, for admins. */
export default function RecognitionOffer() {
  const { t } = useTranslation(["views/people"]);
  const state = useRecognitionState();
  const { change } = useRecognitionSettings();
  const [isKnown, setIsKnown, isLoaded] = useUserPersistence<boolean>(
    "recognition-offer-is-known",
    false,
  );
  const [isBusy, setIsBusy] = useState(false);

  if (!state?.available || state.enabled || !isLoaded || isKnown) {
    return null;
  }

  const turnOn = async () => {
    setIsBusy(true);
    await change({ enabled: true });
    setIsBusy(false);
  };

  return (
    <section
      className="mb-4 flex flex-wrap items-center gap-x-6 gap-y-3 rounded-lg bg-secondary p-4"
      aria-labelledby="recognition-offer"
    >
      <div className="min-w-0 flex-1 basis-64">
        <h3
          id="recognition-offer"
          className="text-balance font-medium text-primary"
        >
          {t("recognition.offer.title")}
        </h3>
        <p className="max-w-prose text-pretty text-sm text-secondary-foreground">
          {t("recognition.offer.text")}
        </p>
      </div>
      <div className="flex flex-wrap gap-2">
        <Button
          size="sm"
          variant="select"
          disabled={isBusy}
          onClick={() => void turnOn()}
        >
          {t("recognition.offer.start")}
        </Button>
        <Button
          size="sm"
          variant="ghost"
          className="text-secondary-foreground"
          disabled={isBusy}
          onClick={() => setIsKnown(true)}
        >
          {t("recognition.offer.later")}
        </Button>
      </div>
    </section>
  );
}
