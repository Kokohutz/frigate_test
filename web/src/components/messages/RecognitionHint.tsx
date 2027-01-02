import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import useSWR from "swr";
import { useKnownPlates, usePlatesState } from "@/hooks/use-plates";
import { useRecognitionState } from "@/hooks/use-recognition";
import { kindOf } from "@/lib/paths/kinds";
import { hasPlate, readsPlates } from "@/lib/plates";
import type { FrigateConfig } from "@/types/frigateConfig";
import type { MessageRule } from "@/types/messages";
import Hint from "./Hint";

/** What a message about somebody with a name, or about a license plate, depends on. */
export default function RecognitionHint({ rule }: { rule: MessageRule }) {
  const { t } = useTranslation(["views/messages"]);
  const people = useRecognitionState();
  const plates = usePlatesState();
  const { names, nobody, objects } = rule;
  const vehicles = useKnownPlates(!!plates?.available && names.length > 0);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });

  if (!config || names.length === 0) {
    return null;
  }

  const isVehicle = (name: string) =>
    /\d/.test(name) || !!vehicles?.some((known) => known.name === name);
  const isAbout = (kind: "people" | "vehicles") =>
    objects.length > 0
      ? objects.some((label) =>
          kind === "people" ? kindOf(label) === "people" : hasPlate(label),
        )
      : names.some((name) => isVehicle(name) === (kind === "vehicles"));

  return (
    <>
      {/* it doesn't depend on that if the server does it itself */}
      {isAbout("people") &&
        people?.available &&
        !config.face_recognition.enabled &&
        (people.enabled && people.name_by_face ? (
          <Hint>{t(nobody ? "names.byMistake" : "names.recognized")}</Hint>
        ) : (
          <Missing page="recognition">{t("names.unrecognized")}</Missing>
        ))}
      {isAbout("vehicles") &&
        plates?.available &&
        !config.lpr.enabled &&
        (readsPlates(config) ? (
          <Hint>{t(nobody ? "plates.byMistake" : "plates.read")}</Hint>
        ) : (
          <Missing page="globalPlates">{t("plates.unread")}</Missing>
        ))}
    </>
  );
}

type MissingProps = { page: string; children: ReactNode };

/** What has to be turned on first. */
function Missing({ page, children }: MissingProps) {
  const { t } = useTranslation(["views/messages"]);

  return (
    <Hint isWarning>
      {children}{" "}
      <Link
        className="whitespace-nowrap rounded-sm text-primary underline underline-offset-2 outline-none focus-visible:ring-2 focus-visible:ring-selected"
        to={`/settings?page=${page}`}
      >
        {t("names.turnOn")}
      </Link>
    </Hint>
  );
}
