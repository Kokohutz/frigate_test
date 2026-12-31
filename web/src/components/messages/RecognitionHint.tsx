import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import useSWR from "swr";
import { useRecognitionState } from "@/hooks/use-recognition";
import { kindOf } from "@/lib/paths/kinds";
import type { FrigateConfig } from "@/types/frigateConfig";
import type { MessageRule } from "@/types/messages";
import Hint from "./Hint";

/** What a message about somebody with a name depends on. */
export default function RecognitionHint({ rule }: { rule: MessageRule }) {
  const { t } = useTranslation(["views/messages"]);
  const state = useRecognitionState();
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const { names, nobody, objects } = rule;
  // the other names are license plates
  const isAboutPeople =
    names.length > 0 &&
    (objects.length === 0 ||
      objects.some((label) => kindOf(label) === "people"));

  // it doesn't depend on that if the server recognizes faces itself
  if (
    !isAboutPeople ||
    !state?.available ||
    config?.face_recognition.enabled !== false
  ) {
    return null;
  }

  if (state.enabled && state.name_by_face) {
    return <Hint>{t(nobody ? "names.byMistake" : "names.recognized")}</Hint>;
  }

  return (
    <Hint isWarning>
      {t("names.unrecognized")}{" "}
      <Link
        className="whitespace-nowrap rounded-sm text-primary underline underline-offset-2 outline-none focus-visible:ring-2 focus-visible:ring-selected"
        to="/settings?page=recognition"
      >
        {t("names.turnOn")}
      </Link>
    </Hint>
  );
}
