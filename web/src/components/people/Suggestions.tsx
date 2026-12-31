import { type ReactNode, useCallback, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useSWRConfig } from "swr";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import NamePicker from "@/components/names/NamePicker";
import PersonPicture from "@/components/names/PersonPicture";
import { Button } from "@/components/ui/button";
import type { KnownName } from "@/hooks/use-names";
import {
  type Answered,
  arrange,
  findUndone,
  type Question,
} from "@/lib/people-recognition/suggestions";
import { linkToGroup, type Who } from "@/lib/people";
import { cn } from "@/lib/utils";
import type { Likeness, RecognitionState, Suggestion } from "@/types/people";
import RecognitionProgress from "./RecognitionProgress";
import SuggestedPictures from "./SuggestedPictures";

/** How long an answered question takes to disappear, in milliseconds. */
const FADE = 150;

/** So many answers can still be taken back. The messages with "Undo" are gone soon. */
const MAX_ANSWERED = 5;

const PERSON = "person";

type SuggestionsProps = {
  /** Whose page this is, or somebody without a name if it's for all of those. */
  who: Who;
  people: KnownName[];
  recognition: RecognitionState | null | undefined;
  suggestions: Suggestion[];
  /** How many there are before somebody asks for more. */
  count: number;
  /** Whether somebody does something else, for which everything has to stay in its place. */
  isPaused: boolean;
  /** All of them return whether it could be saved. */
  onName: (ids: string[], name: string) => Promise<boolean>;
  onRefuse: (ids: string[], name: string) => Promise<boolean>;
  onIgnore: (ids: string[]) => Promise<boolean>;
};

/** Pictures that probably show the same person, to name them all at once. */
export default function Suggestions({
  who,
  people,
  recognition: state,
  suggestions,
  count,
  isPaused,
  ...answers
}: SuggestionsProps) {
  const { t } = useTranslation(["views/people"]);
  const [last, setLast] = useState<Suggestion[]>();
  const [questions, setQuestions] = useState<Question[]>([]);
  const [answered, setAnswered] = useState<Answered[]>([]);
  const [isNaming, setIsNaming] = useState(false);
  const [hasAll, setHasAll] = useState(false);
  const shown = hasAll ? questions : questions.slice(0, count);

  // the name is for those whom somebody has in front of them, not for who comes meanwhile
  if (suggestions !== last && !(last && (isPaused || isNaming))) {
    const fresh = suggestions.filter(
      ({ name }) => !who.name || name === who.name,
    );
    // then all of them are in the order again in which they were before
    const undone = findUndone(answered, fresh);
    setLast(suggestions);
    setQuestions(arrange(undone?.shown ?? shown, fresh));

    if (undone) {
      setAnswered(answered.filter((one) => one !== undone));
    }
  }

  if (questions.length === 0) {
    // whoever has a name isn't the right one to tell about that
    return who.name || !state ? null : (
      <section className="flex max-w-prose flex-col gap-2 pb-6">
        <Title />
        <p className="text-pretty text-sm text-muted-foreground">
          {state.waiting > 0 ? t("suggestions.soon") : t("suggestions.none")}
        </p>
        {state.waiting > 0 && <RecognitionProgress state={state} />}
      </section>
    );
  }

  return (
    <section className="flex flex-col pb-6 [container-type:inline-size]">
      {!who.name && (
        <div className="flex flex-wrap items-baseline justify-between gap-x-4 pb-2">
          <Title />
          {!!state?.waiting && (
            <p className="text-sm tabular-nums text-muted-foreground">
              {t("recognition.progress.some", {
                done: state.done,
                count: state.done + state.waiting,
              })}
            </p>
          )}
        </div>
      )}
      <ul className="divide-y divide-secondary-highlight border-y border-secondary-highlight">
        {shown.map((question) => (
          <Row
            key={question.key}
            question={question}
            person={people.find(
              ({ kind, name }) => kind === "people" && name === question.name,
            )}
            to={linkToGroup(who, question.sightings[0].id)}
            isTheirs={!!who.name}
            {...answers}
            onNaming={setIsNaming}
            onAnswered={() =>
              setAnswered((others) => [
                ...others.slice(1 - MAX_ANSWERED),
                { question, shown },
              ])
            }
          />
        ))}
      </ul>
      {questions.length > count && (
        <Button
          size="sm"
          variant="ghost"
          className="mt-1 self-start text-primary"
          aria-expanded={hasAll}
          onClick={() => setHasAll(!hasAll)}
        >
          {hasAll
            ? t("suggestions.fewer")
            : t("suggestions.all", { count: questions.length })}
        </Button>
      )}
    </section>
  );
}

function Title() {
  const { t } = useTranslation(["views/people"]);

  return (
    <h3 className="text-base font-medium text-primary">
      {t("suggestions.title")}
    </h3>
  );
}

type RowProps = Pick<SuggestionsProps, "onName" | "onRefuse" | "onIgnore"> & {
  question: Question;
  /** Who it may be. */
  person: KnownName | undefined;
  /** Where all the pictures are. */
  to: string;
  /** Whether it's the page of this person. */
  isTheirs: boolean;
  /** @param isNaming - Whether somebody is about to give a name */
  onNaming: (isNaming: boolean) => void;
  onAnswered: () => void;
};

function Row({
  question,
  person,
  to,
  isTheirs,
  onName,
  onRefuse,
  onIgnore,
  onNaming,
  onAnswered,
}: RowProps) {
  const { t } = useTranslation(["views/people", "components/names", "common"]);
  const { name, by, sightings } = question;
  const row = useRef<HTMLLIElement>(null);
  const forget = useForgetSuggestion();
  const [saving, setSaving] = useState<"yes" | "no" | null>(null);
  const [isLeaving, setIsLeaving] = useState(false);
  const isBusy = !!saving || isLeaving;
  const ids = sightings.map(({ id }) => id);
  const count = ids.length;

  const save = async (answer: "yes" | "no", isSaved: Promise<boolean>) => {
    setSaving(answer);
    const isDone = await isSaved;
    setSaving(null);

    if (isDone) {
      onAnswered();
      setIsLeaving(true);
      moveFocus(row.current);
      window.setTimeout(() => {
        forget(ids);
        // there may be others by now of whom the same is asked
        setIsLeaving(false);
      }, FADE);
    }

    return isDone;
  };

  return (
    <li
      ref={row}
      className={cn(
        "flex flex-wrap items-center gap-x-4 gap-y-2.5 py-3 transition-opacity duration-150 ease-out motion-reduce:transition-none",
        isLeaving && "pointer-events-none opacity-0",
      )}
    >
      <div className="flex min-w-0 flex-1 basis-40 items-center gap-3 [@container_(min-width:640px)]:max-w-64">
        {person && !isTheirs && (
          <PersonPicture
            key={person.picture}
            person={person}
            className="size-11"
          />
        )}
        <div className="min-w-0">
          <h4 className="truncate text-sm font-medium text-primary">
            {!name
              ? t("title.person", { ns: "components/names" })
              : t(isTheirs ? "suggestions.isToo" : "suggestions.is", { name })}
          </h4>
          <p className="text-pretty text-xs tabular-nums text-muted-foreground">
            {name
              ? t(`suggestions.by.${toReason(by)}`, { count })
              : t("suggestions.by.nobody", { count })}
          </p>
        </div>
      </div>
      <SuggestedPictures
        className="order-last basis-full [@container_(min-width:640px)]:order-none [@container_(min-width:640px)]:flex-1 [@container_(min-width:640px)]:basis-0"
        sightings={sightings}
        to={to}
      />
      <div className="flex shrink-0 gap-2">
        {name ? (
          <>
            <Answer
              variant="select"
              isBusy={isBusy}
              isSaving={saving === "yes"}
              onClick={() => void save("yes", onName(ids, name))}
            >
              {t("button.yes", { ns: "common" })}
            </Answer>
            <Answer
              isBusy={isBusy}
              isSaving={saving === "no"}
              onClick={() => void save("no", onRefuse(ids, name))}
            >
              {t("button.no", { ns: "common" })}
            </Answer>
          </>
        ) : (
          <>
            <NamePicker
              ids={ids}
              label={PERSON}
              giveName={(ids, name) => save("yes", onName(ids, name))}
              onOpenChange={onNaming}
            >
              <Button size="sm" variant="select" disabled={isBusy}>
                {t("suggestions.name")}
              </Button>
            </NamePicker>
            <Answer
              isBusy={isBusy}
              isSaving={saving === "no"}
              onClick={() => void save("no", onIgnore(ids))}
            >
              {t("suggestions.ignore")}
            </Answer>
          </>
        )}
      </div>
    </li>
  );
}

type AnswerProps = {
  variant?: "select";
  /** Whether any answer is on its way, and whether it's this one. */
  isBusy: boolean;
  isSaving: boolean;
  onClick: () => void;
  children: ReactNode;
};

/** A button that stays as wide as it is while it's saving. */
function Answer({ variant, isBusy, isSaving, onClick, children }: AnswerProps) {
  return (
    <Button
      size="sm"
      variant={variant}
      className="relative"
      disabled={isBusy}
      onClick={onClick}
    >
      <span className={cn(isSaving && "invisible")}>{children}</span>
      {isSaving && <ActivityIndicator className="absolute inset-0" size={16} />}
    </Button>
  );
}

function toReason(by: Likeness[]): "face" | "clothes" | "both" {
  return by.length === 1 ? by[0] : "both";
}

/** Whoever answers with the keyboard goes on with the next one. */
function moveFocus(row: HTMLElement | null) {
  if (row?.contains(document.activeElement)) {
    const next = row.nextElementSibling ?? row.previousElementSibling;
    next?.querySelector("button")?.focus();
  }
}

/** Leave out what's answered, until the server has told what else there is. */
function useForgetSuggestion() {
  const { mutate } = useSWRConfig();

  return useCallback(
    (ids: string[]) => {
      const answered = new Set(ids);
      void mutate<Suggestion[]>("people/groups", (suggestions) =>
        suggestions
          ?.map((one) => ({
            ...one,
            sightings: one.sightings.filter(({ id }) => !answered.has(id)),
          }))
          .filter(({ sightings }) => sightings.length > 0),
      );
    },
    [mutate],
  );
}
