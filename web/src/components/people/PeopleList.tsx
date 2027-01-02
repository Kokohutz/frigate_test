import { type DragEvent, type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuRectangleEllipsis, LuUserX } from "react-icons/lu";
import { Link } from "react-router-dom";
import { CameraNameLabel } from "@/components/camera/FriendlyNameLabel";
import PersonPicture from "@/components/names/PersonPicture";
import { Skeleton } from "@/components/ui/skeleton";
import type { KnownName } from "@/hooks/use-names";
import { usePlatesState } from "@/hooks/use-plates";
import { useTimeText } from "@/hooks/use-time-text";
import { type Kind, KINDS, kindOf } from "@/lib/paths/kinds";
import {
  hasDragged,
  linkToPerson,
  linkToPlates,
  readDragged,
  type Who,
} from "@/lib/people";
import { cn } from "@/lib/utils";

type PeopleListProps = {
  people: KnownName[];
  isLoading: boolean;
  /** What to say if nobody knows who has a name. */
  failure: ReactNode;
  /** How many people have no name. */
  strangers: number | undefined;
  chosen: Who | "plates";
  /** Whether somebody drags pictures of those that are chosen. */
  isDragging: boolean;
  /** Somebody has dropped them on a name, or where there is none. */
  onDrop: (ids: string[], name: string) => void;
  className?: string;
};

/** Everybody who has a name, by kinds, and those who have none. */
export default function PeopleList({
  people,
  isLoading,
  failure,
  strangers,
  chosen,
  isDragging,
  onDrop,
  className,
}: PeopleListProps) {
  const { t, i18n } = useTranslation(["views/people"]);
  const timeText = useTimeText();
  const hasPlates = !!usePlatesState()?.available || chosen === "plates";
  const who = chosen === "plates" ? null : chosen;
  const kinds = KINDS.map((kind) => ({
    kind,
    members: people.filter(({ label }) => kindOf(label) === kind),
  })).filter(({ members }) => members.length > 0);
  const isOf = (kind: Kind) => !!who && kindOf(who.label) === kind;

  return (
    <nav
      className={cn(
        "scrollbar-container flex flex-col gap-4 overflow-y-auto pb-2 pr-1",
        className,
      )}
      aria-label={t("list.title")}
    >
      <ul>
        <Row
          to={linkToPerson(null)}
          isChosen={who?.name === ""}
          canTake={isDragging && !!who?.name}
          onDrop={(ids) => onDrop(ids, "")}
          picture={
            <span
              className={cn(
                "flex size-10 shrink-0 items-center justify-center rounded-full text-secondary-foreground",
                who?.name === "" ? "bg-background" : "bg-secondary",
              )}
            >
              <LuUserX className="size-5" aria-hidden />
            </span>
          }
          name={t("nobody")}
          count={strangers?.toLocaleString(i18n.language)}
        />
        {hasPlates && (
          <Row
            to={linkToPlates()}
            isChosen={!who}
            canTake={false}
            onDrop={() => undefined}
            picture={
              <span
                className={cn(
                  "flex size-10 shrink-0 items-center justify-center rounded-full text-secondary-foreground",
                  who ? "bg-secondary" : "bg-background",
                )}
              >
                <LuRectangleEllipsis className="size-5" aria-hidden />
              </span>
            }
            name={t("plates")}
            count={undefined}
          />
        )}
      </ul>
      {isLoading && (
        <div className="flex flex-col gap-3 px-2">
          {Array.from({ length: 4 }, (_, i) => (
            <div key={i} className="flex items-center gap-3">
              <Skeleton className="size-10 shrink-0 rounded-full" />
              <Skeleton className="h-4 w-2/3" />
            </div>
          ))}
        </div>
      )}
      {failure ||
        (!isLoading && people.length === 0 && (
          <p className="px-2 text-sm text-muted-foreground">
            {t("list.empty")}
          </p>
        ))}
      {kinds.map(({ kind, members }) => (
        <section key={kind}>
          <h4 className="px-2 pb-1 text-sm font-medium text-primary">
            {t(`kinds.${kind}`)}
          </h4>
          <ul>
            {members.map((person) => {
              const { name, count, last_seen, camera } = person;
              const isChosen = isOf(kind) && name === who?.name;

              return (
                <Row
                  key={name}
                  to={linkToPerson(person)}
                  isChosen={isChosen}
                  canTake={isDragging && isOf(kind) && !isChosen}
                  onDrop={(ids) => onDrop(ids, name)}
                  picture={
                    <PersonPicture person={person} className="size-10" />
                  }
                  name={name}
                  count={count.toLocaleString(i18n.language)}
                >
                  {last_seen && camera ? (
                    <span className="flex">
                      <span className="shrink-0 whitespace-pre">
                        {`${timeText(last_seen, "moment")}, `}
                      </span>
                      <CameraNameLabel
                        className="cursor-[inherit] truncate leading-4 smart-capitalize"
                        camera={camera}
                      />
                    </span>
                  ) : (
                    t("list.notSeen")
                  )}
                </Row>
              );
            })}
          </ul>
        </section>
      ))}
    </nav>
  );
}

type RowProps = {
  to: string;
  isChosen: boolean;
  /** Whether what's dragged right now can be dropped here. */
  canTake: boolean;
  onDrop: (ids: string[]) => void;
  picture: ReactNode;
  name: string;
  count: string | undefined;
  /** When and where that was the last time. */
  children?: ReactNode;
};

function Row({
  to,
  isChosen,
  canTake,
  onDrop,
  picture,
  name,
  count,
  children,
}: RowProps) {
  const [isOver, setIsOver] = useState(false);
  const accept = (event: DragEvent) => {
    if (canTake && hasDragged(event.dataTransfer)) {
      event.preventDefault();
      event.dataTransfer.dropEffect = "link";
      setIsOver(true);
    }
  };

  return (
    <li>
      <Link
        to={to}
        replace
        draggable={false}
        aria-current={isChosen}
        className={cn(
          "flex min-h-14 items-center gap-3 rounded-lg px-2 py-1.5 outline-none transition-[background-color,box-shadow,opacity] duration-150 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-selected motion-reduce:transition-none",
          isChosen ? "bg-secondary" : "hover:bg-secondary/60",
          canTake && "ring-1 ring-inset ring-selected/50",
          canTake && isOver && "bg-selected/20 ring-2 ring-selected",
        )}
        onDragEnter={accept}
        onDragOver={accept}
        onDragLeave={({ currentTarget, relatedTarget }) => {
          if (!currentTarget.contains(relatedTarget as Node | null)) {
            setIsOver(false);
          }
        }}
        onDrop={(event) => {
          event.preventDefault();
          setIsOver(false);

          if (canTake) {
            onDrop(readDragged(event.dataTransfer));
          }
        }}
      >
        {picture}
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-medium text-primary">
            {name}
          </span>
          {children && (
            <span className="block truncate text-xs text-muted-foreground">
              {children}
            </span>
          )}
        </span>
        <span className="text-xs tabular-nums text-muted-foreground">
          {count}
        </span>
      </Link>
    </li>
  );
}
