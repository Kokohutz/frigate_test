import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import NamePicker from "@/components/names/NamePicker";
import { Button } from "@/components/ui/button";
import { useRegularPlates } from "@/hooks/use-plates";
import { useUserPersistence } from "@/hooks/use-user-persistence";
import { linkToPlates } from "@/lib/people";
import { VehiclePicture } from "./PlateRow";
import PlateText from "./PlateText";

/** So many at once, as the list of vehicles is below. */
const MAX_SHOWN = 3;

type RegularPlatesProps = {
  /** Whether somebody does something else, for which everything has to stay in its place. */
  isPaused: boolean;
  /** One of them has a name now. */
  onNamed: () => void;
};

/** Asks whose the vehicles are that come by again and again. */
export default function RegularPlates({
  isPaused,
  onNamed,
}: RegularPlatesProps) {
  const { t } = useTranslation(["views/plates"]);
  const [isNaming, setIsNaming] = useState(false);
  const regulars = useRegularPlates(isPaused || isNaming);
  const [ignored = [], setIgnored, isLoaded] = useUserPersistence<string[]>(
    "ignored-plates",
    [],
  );
  const shown = (regulars ?? [])
    .filter(({ plate }) => !ignored.includes(plate))
    .slice(0, MAX_SHOWN);

  if (!isLoaded || shown.length === 0) {
    return null;
  }

  return (
    <section className="pb-6" aria-labelledby="regular-plates">
      <h3
        id="regular-plates"
        className="pb-2 text-base font-medium text-primary"
      >
        {t("regulars.title")}
      </h3>
      <ul className="divide-y divide-secondary-highlight border-y border-secondary-highlight">
        {shown.map(({ plate, days, latest }) => (
          <li
            key={plate}
            className="flex flex-wrap items-center gap-x-4 gap-y-2 py-3"
          >
            <Link
              to={linkToPlates(plate)}
              replace
              className="flex min-w-0 flex-1 basis-56 items-center gap-3 rounded-lg outline-none focus-visible:ring-2 focus-visible:ring-selected"
              title={t("regulars.show", { plate })}
            >
              <VehiclePicture sighting={latest} className="size-14" />
              <span className="min-w-0">
                <PlateText className="block truncate text-lg leading-6 text-primary">
                  {plate}
                </PlateText>
                <span className="block text-sm tabular-nums text-muted-foreground">
                  {t("regulars.days", { count: days })}
                </span>
              </span>
            </Link>
            <div className="flex flex-wrap gap-2">
              <NamePicker
                ids={[latest.id]}
                label={latest.label}
                onNamed={onNamed}
                onUndone={onNamed}
                onOpenChange={setIsNaming}
              >
                <Button size="sm" variant="select">
                  {t("regulars.name")}
                </Button>
              </NamePicker>
              <Button
                size="sm"
                variant="ghost"
                className="text-secondary-foreground"
                onClick={() => setIgnored([...ignored, plate])}
              >
                {t("regulars.ignore")}
              </Button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
