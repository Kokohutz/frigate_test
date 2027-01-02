import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import useSWR from "swr";
import { useKnownPlates, usePlatesState } from "@/hooks/use-plates";
import {
  useIsAnyFaceKnown,
  useRecognitionState,
} from "@/hooks/use-recognition";
import { noticesPackages, PACKAGES } from "@/lib/packages";
import { kindOf } from "@/lib/paths/kinds";
import { hasPlate, readsPlates } from "@/lib/plates";
import { searchesWithDevices } from "@/lib/search";
import type { FrigateConfig } from "@/types/frigateConfig";
import type { MessageRule } from "@/types/messages";
import Hint from "./Hint";

/** What a message depends on that's about something the server itself can't see. */
export default function RecognitionHint({ rule }: { rule: MessageRule }) {
  const { t } = useTranslation(["views/messages"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  // the list of rules tells if nobody notices them at all
  const isAboutPackages =
    noticesPackages(config) &&
    rule.objects.some((label) => PACKAGES.includes(label));

  return (
    <>
      <NameHint rule={rule} />
      {rule.looks.length > 0 &&
        (searchesWithDevices(config) ? (
          <Hint>{t("looks.certain")}</Hint>
        ) : (
          <Missing page="globalPictureSearch">{t("looks.off")}</Missing>
        ))}
      {isAboutPackages && <Hint>{t("packages.noticed")}</Hint>}
    </>
  );
}

/** The same for somebody with a name, or for a license plate. */
function NameHint({ rule }: { rule: MessageRule }) {
  const { t } = useTranslation(["views/messages"]);
  const people = useRecognitionState();
  const plates = usePlatesState();
  const { names, nobody, objects, strangers } = rule;
  const isAnyFaceKnown = useIsAnyFaceKnown(strangers);
  const vehicles = useKnownPlates(!!plates?.available && names.length > 0);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });

  if (!config || (names.length === 0 && !strangers)) {
    return null;
  }

  const isVehicle = (name: string) =>
    /\d/.test(name) || !!vehicles?.some((known) => known.name === name);
  const isAbout = (kind: "people" | "vehicles") =>
    objects.length > 0
      ? objects.some((label) =>
          kind === "people" ? kindOf(label) === "people" : hasPlate(label),
        )
      : strangers ||
        names.some((name) => isVehicle(name) === (kind === "vehicles"));
  const arePeopleNamed = people?.enabled && people.name_by_face;

  if (strangers) {
    return (
      <>
        {isAbout("people") &&
          people?.available &&
          (!arePeopleNamed ? (
            <Missing page="recognition">{t("names.unrecognized")}</Missing>
          ) : isAnyFaceKnown === false ? (
            <Hint isWarning>
              {t("strangers.nobodyKnown")}{" "}
              <HintLink to="/people">{t("strangers.giveNames")}</HintLink>
            </Hint>
          ) : (
            <Hint>{t("strangers.people")}</Hint>
          ))}
        {isAbout("vehicles") &&
          plates?.available &&
          (readsPlates(config) || config.lpr.enabled ? (
            <Hint>{t("strangers.vehicles")}</Hint>
          ) : (
            <Missing page="globalPlates">{t("plates.unread")}</Missing>
          ))}
      </>
    );
  }

  return (
    <>
      {/* it doesn't depend on that if the server does it itself */}
      {isAbout("people") &&
        people?.available &&
        !config.face_recognition.enabled &&
        (arePeopleNamed ? (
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
      <HintLink to={`/settings?page=${page}`}>{t("names.turnOn")}</HintLink>
    </Hint>
  );
}

function HintLink({ to, children }: { to: string; children: ReactNode }) {
  return (
    <Link
      className="whitespace-nowrap rounded-sm text-primary underline underline-offset-2 outline-none focus-visible:ring-2 focus-visible:ring-selected"
      to={to}
    >
      {children}
    </Link>
  );
}
