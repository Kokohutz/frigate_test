import { useCallback, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import NamePicker from "@/components/names/NamePicker";
import PersonPicture from "@/components/names/PersonPicture";
import PickBar from "@/components/people/PickBar";
import SightingGrid from "@/components/people/SightingGrid";
import { Button } from "@/components/ui/button";
import type { KnownName } from "@/hooks/use-names";
import type { Sighting } from "@/hooks/use-sightings";
import { COLUMN, SCROLLER } from "./columns";

const PERSON = "person";
const NONE: ReadonlySet<string> = new Set();
const nothing = () => {};

type GroupViewProps = {
  title: string;
  /** What happens to those who are left out. */
  hint: string;
  sightings: Sighting[];
  /** Who they probably all are, unless nobody knows. */
  name: string | null;
  person: KnownName | undefined;
  /** Whether it matters which camera it was. */
  hasCameras: boolean;
  /**
   * @param others - Those of them who are somebody else
   * @returns Whether it could be saved
   */
  onName: (ids: string[], name: string, others: string[]) => Promise<boolean>;
  /** It's none of them. */
  onRefuse: (ids: string[], name: string) => Promise<boolean>;
  onClose: () => void;
};

/** Pictures that probably all show the same person, to leave out whoever is another one. */
export default function GroupView({
  title,
  hint,
  sightings,
  name,
  person,
  hasCameras,
  onName,
  onRefuse,
  onClose,
}: GroupViewProps) {
  const { t } = useTranslation(["views/people", "common"]);
  const inOrder = useMemo(
    () => [...sightings].sort((a, b) => b.start_time - a.start_time),
    [sightings],
  );
  const ids = useMemo(() => inOrder.map(({ id }) => id), [inOrder]);
  const [others, setOthers] = useState<string[]>([]);
  const picked = useMemo(
    () => ids.filter((id) => !others.includes(id)),
    [ids, others],
  );
  const [isBusy, setIsBusy] = useState(false);

  const lastTapped = useRef<string | null>(null);
  const pick = useCallback(
    (id: string, isRange: boolean) => {
      const from = ids.indexOf(lastTapped.current ?? id);
      const to = ids.indexOf(id);
      const range = isRange
        ? ids.slice(Math.min(from, to), Math.max(from, to) + 1)
        : [id];
      lastTapped.current = id;
      setOthers((others) => {
        const rest = others.filter((other) => !range.includes(other));
        // all of them become what the last one does
        return others.includes(id) ? rest : [...rest, ...range];
      });
    },
    [ids],
  );

  const save = async (saving: Promise<boolean>) => {
    setIsBusy(true);
    const isDone = await saving;

    if (isDone) {
      onClose();
    } else {
      setIsBusy(false);
    }

    return isDone;
  };

  return (
    <div className={COLUMN}>
      <header className="flex shrink-0 items-center gap-3 pb-3">
        {person && (
          <PersonPicture
            key={person.picture}
            person={person}
            className="size-14"
          />
        )}
        <div className="min-w-0">
          <h2 className="truncate text-lg font-semibold leading-9 text-primary">
            {title}
          </h2>
          <p className="text-pretty text-sm text-muted-foreground">{hint}</p>
        </div>
      </header>
      <div className={SCROLLER}>
        <SightingGrid
          sightings={inOrder}
          hasMore={false}
          onMore={nothing}
          hasCameras={hasCameras}
          openedId={null}
          onOpen={null}
          picked={picked}
          onPick={isBusy ? null : pick}
          leaving={NONE}
          onDrag={null}
        />
      </div>
      <PickBar
        text={t("suggestions.chosen", {
          count: picked.length,
          all: ids.length,
        })}
      >
        {!name ? (
          <NamePicker
            ids={picked}
            label={PERSON}
            giveName={(ids, name) => save(onName(ids, name, others))}
          >
            <Button
              size="sm"
              variant="select"
              disabled={isBusy || picked.length === 0}
            >
              {t("suggestions.name")}
            </Button>
          </NamePicker>
        ) : picked.length > 0 ? (
          <Button
            size="sm"
            variant="select"
            className="max-w-full"
            disabled={isBusy}
            onClick={() => void save(onName(picked, name, others))}
          >
            <span className="truncate">{t("suggestions.yes", { name })}</span>
          </Button>
        ) : (
          <Button
            size="sm"
            variant="select"
            className="max-w-full"
            disabled={isBusy}
            onClick={() => void save(onRefuse(ids, name))}
          >
            <span className="truncate">
              {t("suggestions.nobody", { name })}
            </span>
          </Button>
        )}
        <Button size="sm" disabled={isBusy} onClick={onClose}>
          {t("button.cancel", { ns: "common" })}
        </Button>
      </PickBar>
    </div>
  );
}
