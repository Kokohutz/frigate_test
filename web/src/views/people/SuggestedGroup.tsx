import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Navigate } from "react-router-dom";
import { SightingSkeleton } from "@/components/people/SightingGrid";
import type { KnownName } from "@/hooks/use-names";
import { linkToPerson, type Who } from "@/lib/people";
import type { Suggestion } from "@/types/people";
import { COLUMN } from "./columns";
import GroupView from "./GroupView";

type SuggestedGroupProps = {
  /** Of one of them, as there may be more of them by now. */
  id: string;
  /** Whose page it's on. */
  who: Who;
  /** All that there are, null if there won't be any, and undefined until it's known. */
  suggestions: Suggestion[] | null | undefined;
  people: KnownName[];
  hasCameras: boolean;
  onName: (ids: string[], name: string, others: string[]) => Promise<boolean>;
  onRefuse: (ids: string[], name: string) => Promise<boolean>;
  onClose: () => void;
};

/** Those without a name who are probably the same person. */
export default function SuggestedGroup({
  id,
  who,
  suggestions,
  people,
  ...rest
}: SuggestedGroupProps) {
  const { t } = useTranslation(["views/people", "components/names"]);
  // they stay as they are, as somebody is going through them
  const [group, setGroup] = useState<Suggestion | null>();

  if (group === undefined && suggestions !== undefined) {
    const isMeant = ({ sightings }: Suggestion) =>
      sightings.some((sighting) => sighting.id === id);
    setGroup(suggestions?.find(isMeant) ?? null);
  }

  if (group === undefined) {
    return (
      <div className={COLUMN}>
        <SightingSkeleton />
      </div>
    );
  }

  if (group === null) {
    // they have a name by now, or nobody is compared any more
    return <Navigate to={linkToPerson(who)} replace />;
  }

  const { name, sightings } = group;

  return (
    <GroupView
      {...rest}
      title={
        name
          ? t("suggestions.is", { name })
          : t("title.person", { ns: "components/names" })
      }
      hint={t("suggestions.hint")}
      name={name}
      sightings={sightings}
      person={people.find(
        (person) => person.kind === "people" && person.name === name,
      )}
    />
  );
}
