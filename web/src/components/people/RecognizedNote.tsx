import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import Hint from "@/components/messages/Hint";
import { linkToRecognized, type Who } from "@/lib/people";
import type { Acquaintance } from "@/types/people";

type RecognizedNoteProps = {
  who: Who;
  /** How often somebody was recognized without anybody saying who it is. */
  count: number | null | undefined;
  acquaintance: Acquaintance | null | undefined;
};

/** How well somebody is known, and a way to see whether they were always recognized right. */
export default function RecognizedNote({
  who,
  count,
  acquaintance,
}: RecognizedNoteProps) {
  const { t } = useTranslation(["views/people"]);

  return (
    <>
      {!!count && (
        <p className="basis-full text-pretty text-sm text-muted-foreground">
          {t("byItself.some", { count })}{" "}
          <Link
            className="inline-block rounded-sm py-1 text-primary underline underline-offset-4 outline-none focus-visible:ring-2 focus-visible:ring-selected"
            to={linkToRecognized(who)}
          >
            {t("byItself.check")}
          </Link>
        </p>
      )}
      {acquaintance?.faces === 0 && (
        <div className="max-w-prose basis-full text-muted-foreground">
          <Hint>{t("person.faceless", { name: who.name })}</Hint>
        </div>
      )}
    </>
  );
}
