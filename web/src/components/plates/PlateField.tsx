import { useState } from "react";
import { useTranslation } from "react-i18next";
import { LuPencil } from "react-icons/lu";
import { Button } from "@/components/ui/button";
import type { PlateSighting } from "@/types/plates";
import PlateForm from "./PlateForm";
import PlatePicture from "./PlatePicture";

type PlateFieldProps = {
  sighting: PlateSighting;
  /** @param plate - Null if nobody can read it */
  onCorrect: (plate: string | null) => Promise<boolean>;
};

/** What the plate of a vehicle looks like, and the place to correct what it says. */
export default function PlateField({ sighting, onCorrect }: PlateFieldProps) {
  const { t } = useTranslation(["views/plates"]);
  const { id, plate, is_sure, has_plate_picture } = sighting;
  const [isCorrecting, setIsCorrecting] = useState(false);
  const [isBusy, setIsBusy] = useState(false);

  const correct = async (plate: string | null) => {
    setIsBusy(true);

    if (await onCorrect(plate)) {
      setIsCorrecting(false);
    }

    setIsBusy(false);
  };

  return (
    <div className="flex flex-col items-start gap-2">
      {has_plate_picture && (
        <PlatePicture
          id={id}
          className="h-16 max-w-full"
          alt={t("correct.picture")}
        />
      )}
      {is_sure && !isCorrecting ? (
        <Button
          size="sm"
          variant="ghost"
          className="-mx-2 h-10 gap-2 px-2"
          onClick={() => setIsCorrecting(true)}
        >
          <LuPencil className="size-4" aria-hidden />
          {t("correct.button")}
        </Button>
      ) : (
        <div className="flex w-full flex-col items-start gap-1">
          <div className="w-full">
            <PlateForm
              label={t(is_sure ? "correct.label" : "correct.unsure")}
              plate={plate}
              button={t("correct.save")}
              isBusy={isBusy}
              hasFocus={isCorrecting}
              onSave={(plate) => void correct(plate)}
            />
          </div>
          <Button
            size="sm"
            variant="ghost"
            className="-mx-2 h-10 px-2 text-secondary-foreground"
            disabled={isBusy}
            onClick={() => void correct(null)}
          >
            {t("correct.unreadable")}
          </Button>
        </div>
      )}
    </div>
  );
}
