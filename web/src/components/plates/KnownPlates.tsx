import { useState } from "react";
import { useTranslation } from "react-i18next";
import { LuPlus, LuX } from "react-icons/lu";
import { Link } from "react-router-dom";
import PlatformAwareDialog from "@/components/overlay/dialog/PlatformAwareDialog";
import { Button } from "@/components/ui/button";
import { useChangePlates, useKnownPlates } from "@/hooks/use-plates";
import { linkToPlates } from "@/lib/people";
import PlateForm from "./PlateForm";
import PlateText from "./PlateText";

/** The plates of a vehicle that has a name, for admins. */
export default function KnownPlates({ name }: { name: string }) {
  const { t } = useTranslation(["views/plates"]);
  const known = useKnownPlates();
  const { add, remove } = useChangePlates();
  const [isOpen, setIsOpen] = useState(false);
  const [isBusy, setIsBusy] = useState(false);

  if (!known) {
    return null;
  }

  const plates = known.filter((other) => other.name === name);
  const wait = async (saving: Promise<boolean>) => {
    setIsBusy(true);
    const isDone = await saving;
    setIsBusy(false);
    return isDone;
  };

  return (
    <div
      className="flex basis-full flex-wrap items-center gap-2"
      role="group"
      aria-label={t("known.title")}
    >
      {plates.map(({ plate }) => (
        <span
          key={plate}
          className="flex items-center rounded-md border border-input"
        >
          <Link
            to={linkToPlates(plate)}
            className="flex h-9 items-center rounded-l-md px-3 outline-none focus-visible:ring-2 focus-visible:ring-selected [@media(hover:hover)]:hover:bg-secondary"
            title={t("known.show", { plate })}
          >
            <PlateText className="text-sm">{plate}</PlateText>
          </Link>
          <button
            type="button"
            className="flex size-9 items-center justify-center rounded-r-md text-muted-foreground outline-none focus-visible:ring-2 focus-visible:ring-selected disabled:opacity-50 [@media(hover:hover)]:hover:bg-secondary [@media(hover:hover)]:hover:text-primary"
            aria-label={t("known.remove", { plate })}
            title={t("known.remove", { plate })}
            disabled={isBusy}
            onClick={() => void wait(remove(plate))}
          >
            <LuX className="size-4" aria-hidden />
          </button>
        </span>
      ))}
      <PlatformAwareDialog
        open={isOpen}
        onOpenChange={setIsOpen}
        trigger={
          <Button size="sm" variant="ghost" className="h-9 gap-2 px-2">
            <LuPlus className="size-4" aria-hidden />
            {t("known.add")}
          </Button>
        }
        contentClassName="w-full p-4 md:w-80"
        content={
          <PlateForm
            label={t("known.label", { name })}
            button={t("correct.save")}
            isBusy={isBusy}
            hasFocus
            onSave={(plate) =>
              void wait(add(plate, name)).then(
                (isDone) => isDone && setIsOpen(false),
              )
            }
          />
        }
      />
    </div>
  );
}
