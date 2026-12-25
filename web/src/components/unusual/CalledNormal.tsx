import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { baseUrl } from "@/api/baseUrl";
import { Button } from "@/components/ui/button";
import { Habit, useHabits } from "@/hooks/use-habits";
import { useTimeText } from "@/hooks/use-time-text";
import { useUnusualText } from "@/hooks/use-unusual-text";
import { getTranslatedLabel } from "@/utils/i18n";
import { getIconForLabel } from "@/utils/iconUtil";

/** How many are shown at first. */
const FEW = 4;

type CalledNormalProps = {
  /** What's known about each kind of objects. */
  objects: Record<string, Habit>;
  onError: (error: unknown) => void;
};

/** Lists what somebody has called normal, so that it can be taken back. */
export default function CalledNormal({ objects, onError }: CalledNormalProps) {
  const { t } = useTranslation(["views/settings", "views/events"]);
  const { callUnusual } = useHabits();
  const [isAll, setIsAll] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);

  const all = Object.entries(objects)
    .flatMap(([kind, { accepted }]) =>
      accepted.map((one) => ({ ...one, kind })),
    )
    .sort((a, b) => b.until - a.until);

  if (all.length === 0) {
    return null;
  }

  const takeBack = (id: string) => {
    setBusyId(id);
    callUnusual(id)
      .catch(onError)
      .finally(() => setBusyId(null));
  };

  return (
    <div className="flex flex-col gap-2">
      <div className="text-sm text-primary">
        {t("usualActivity.normal.title")}
      </div>
      <ul className="flex flex-col gap-2">
        {all.slice(0, isAll ? undefined : FEW).map((one) => (
          <li key={one.id} className="flex items-center gap-3 text-sm">
            <Picture id={one.id} kind={one.kind} />
            <Description {...one} />
            <Button
              className="ml-auto h-8 shrink-0 text-xs"
              variant="outline"
              size="sm"
              disabled={busyId !== null}
              onClick={() => takeBack(one.id)}
            >
              {t("unusual.normal.undo", { ns: "views/events" })}
            </Button>
          </li>
        ))}
      </ul>
      {all.length > FEW && !isAll && (
        <Button
          className="self-start px-0"
          variant="link"
          size="sm"
          onClick={() => setIsAll(true)}
        >
          {t("usualActivity.normal.all", { count: all.length })}
        </Button>
      )}
    </div>
  );
}

type Accepted = Habit["accepted"][number] & { kind: string };

function Description({ kind, reason, until }: Accepted) {
  const { t } = useTranslation(["views/settings"]);
  const { reasonText } = useUnusualText();
  const timeText = useTimeText();

  return (
    <div className="min-w-0">
      <div className="truncate text-primary">
        <span className="smart-capitalize">{getTranslatedLabel(kind)}</span>
        {" · "}
        {reasonText(reason)}
      </div>
      <div className="text-xs text-muted-foreground">
        {t("usualActivity.normal.until", { date: timeText(until, "date") })}
      </div>
    </div>
  );
}

/** The object itself may have been deleted long ago. */
function Picture({ id, kind }: { id: string; kind: string }) {
  const { t } = useTranslation(["views/settings"]);
  const [isGone, setIsGone] = useState(false);

  if (isGone) {
    return (
      <div className="flex size-10 shrink-0 items-center justify-center rounded-md bg-secondary">
        {getIconForLabel(kind, "object", "size-5 text-muted-foreground")}
      </div>
    );
  }

  return (
    <Link
      className="shrink-0 rounded-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      to={`/explore?event_id=${id}`}
      aria-label={t("usualActivity.normal.open")}
    >
      <img
        className="size-10 rounded-md bg-secondary object-cover"
        src={`${baseUrl}api/events/${id}/thumbnail.webp`}
        alt=""
        loading="lazy"
        onError={() => setIsGone(true)}
      />
    </Link>
  );
}
