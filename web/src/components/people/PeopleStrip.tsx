import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { LuRectangleEllipsis, LuUserX } from "react-icons/lu";
import { Link } from "react-router-dom";
import PersonPicture from "@/components/names/PersonPicture";
import { ScrollRow } from "@/components/ui/scroll-row";
import { Skeleton } from "@/components/ui/skeleton";
import type { KnownName } from "@/hooks/use-names";
import { usePlatesState } from "@/hooks/use-plates";
import { kindOf } from "@/lib/paths/kinds";
import { linkToPerson, linkToPlates, type Who } from "@/lib/people";
import { cn } from "@/lib/utils";

type PeopleStripProps = {
  people: KnownName[];
  isLoading: boolean;
  chosen: Who | "plates";
};

/** Everybody who has a name next to each other, for narrow screens. */
export default function PeopleStrip({
  people,
  isLoading,
  chosen,
}: PeopleStripProps) {
  const { t } = useTranslation(["views/people"]);
  const hasPlates = !!usePlatesState()?.available || chosen === "plates";
  const who = chosen === "plates" ? null : chosen;

  if (people.length === 0 && !isLoading && !hasPlates) {
    return null;
  }

  return (
    <nav className="-mx-2 shrink-0" aria-label={t("list.title")}>
      <ScrollRow active={who ? `${who.label}/${who.name}` : "plates"}>
        <ul className="flex gap-1 px-2 pb-3 pt-1">
          <Item
            to={linkToPerson(null)}
            isChosen={who?.name === ""}
            name={t("nobody")}
          >
            <span className="flex size-14 items-center justify-center rounded-full bg-secondary text-secondary-foreground">
              <LuUserX className="size-6" aria-hidden />
            </span>
          </Item>
          {hasPlates && (
            <Item to={linkToPlates()} isChosen={!who} name={t("platesInShort")}>
              <span className="flex size-14 items-center justify-center rounded-full bg-secondary text-secondary-foreground">
                <LuRectangleEllipsis className="size-6" aria-hidden />
              </span>
            </Item>
          )}
          {people.map((person) => (
            <Item
              key={`${person.kind}/${person.name}`}
              to={linkToPerson(person)}
              isChosen={
                person.name === who?.name &&
                kindOf(person.label) === kindOf(who.label)
              }
              name={person.name}
            >
              <PersonPicture person={person} className="size-14" />
            </Item>
          ))}
          {isLoading &&
            Array.from({ length: 5 }, (_, i) => (
              <li
                key={i}
                className="flex w-[4.75rem] shrink-0 flex-col items-center gap-1.5 pb-1 pt-1.5"
                aria-hidden
              >
                <Skeleton className="size-14 rounded-full" />
                <Skeleton className="h-4 w-12" />
              </li>
            ))}
        </ul>
      </ScrollRow>
    </nav>
  );
}

type ItemProps = {
  to: string;
  isChosen: boolean;
  name: string;
  children: ReactNode;
};

function Item({ to, isChosen, name, children }: ItemProps) {
  return (
    <li>
      <Link
        to={to}
        replace
        aria-current={isChosen}
        className="group flex w-[4.75rem] flex-col items-center gap-1.5 rounded-lg pb-1 pt-1.5 outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-selected"
      >
        <span
          className={cn(
            "rounded-full",
            isChosen &&
              "ring-2 ring-selected ring-offset-2 ring-offset-background",
          )}
        >
          {children}
        </span>
        <span
          className={cn(
            "w-full truncate text-center text-xs",
            isChosen ? "font-medium text-primary" : "text-muted-foreground",
          )}
        >
          {name}
        </span>
      </Link>
    </li>
  );
}
