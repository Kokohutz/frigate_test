import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { useKnownNames } from "@/hooks/use-names";
import { useAnswers } from "@/hooks/use-recognition";
import type { Guess } from "@/types/people";
import PersonPicture from "./PersonPicture";

type GuessQuestionProps = {
  /** The tracked object it's about. */
  id: string;
  /** Who it may be. */
  guess: Guess;
  isBusy: boolean;
  onYes: () => void;
};

/** Ask whether it's somebody whom it looks like. */
export default function GuessQuestion({
  id,
  guess: { name },
  isBusy,
  onYes,
}: GuessQuestionProps) {
  const { t } = useTranslation(["views/people", "common"]);
  const { names } = useKnownNames("person");
  const { refuse } = useAnswers();
  const person = names.find((person) => person.name === name);

  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
      <div className="flex min-w-0 flex-1 basis-32 items-center gap-3">
        {person && (
          <PersonPicture
            key={person.picture}
            person={person}
            className="size-9"
          />
        )}
        <p className="min-w-0 text-pretty text-sm font-medium [overflow-wrap:anywhere]">
          {t("suggestions.is", { name })}
        </p>
      </div>
      <div className="flex shrink-0 gap-2">
        <Button size="sm" variant="select" disabled={isBusy} onClick={onYes}>
          {t("button.yes", { ns: "common" })}
        </Button>
        <Button
          size="sm"
          variant="outline"
          disabled={isBusy}
          onClick={() => void refuse([id], name)}
        >
          {t("button.no", { ns: "common" })}
        </Button>
      </div>
    </div>
  );
}
