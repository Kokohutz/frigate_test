import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Navigate } from "react-router-dom";
import type { ToastT } from "sonner";
import { SightingSkeleton } from "@/components/people/SightingGrid";
import { type KnownName, useCheckName } from "@/hooks/use-names";
import { useRecognized } from "@/hooks/use-sightings";
import { linkToPerson, type Who } from "@/lib/people";
import { COLUMN } from "./columns";
import GroupView from "./GroupView";

type RecognizedGroupProps = {
  who: Who;
  person: KnownName | undefined;
  hasCameras: boolean;
  /** Where to say that it's done. */
  position: ToastT["position"];
  /** Also after it was taken back. */
  onChanged: () => void;
  onClose: () => void;
};

/** Those who got somebody's name by themselves, to see whether that's right. */
export default function RecognizedGroup({
  who,
  person,
  hasCameras,
  position,
  onChanged,
  onClose,
}: RecognizedGroupProps) {
  const { t } = useTranslation(["views/people"]);
  const { name } = who;
  const { sightings, hasFailed } = useRecognized(who);
  const checkName = useCheckName();
  const [isSaving, setIsSaving] = useState(false);

  if (!sightings && !hasFailed) {
    return (
      <div className={COLUMN}>
        <SightingSkeleton />
      </div>
    );
  }

  // once it's saved, there's nobody left to check, but somebody goes back anyway
  if (!sightings || (sightings.length === 0 && !isSaving)) {
    return <Navigate to={linkToPerson(who)} replace />;
  }

  const save = async (wrong: string[]) => {
    setIsSaving(true);
    const isDone = await checkName(name, sightings, {
      wrong,
      onUndone: onChanged,
      position,
    });

    if (isDone) {
      onChanged();
    } else {
      setIsSaving(false);
    }

    return isDone;
  };

  return (
    <GroupView
      title={t("byItself.title", { name })}
      hint={t("byItself.hint")}
      name={name}
      sightings={sightings}
      person={person}
      hasCameras={hasCameras}
      onName={(_, __, others) => save(others)}
      onRefuse={save}
      onClose={onClose}
    />
  );
}
