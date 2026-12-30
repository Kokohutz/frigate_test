import { FormEvent, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useKnownNames } from "@/hooks/use-names";
import { useTimeText } from "@/hooks/use-time-text";
import { isSameName } from "@/lib/names";
import PersonPicture from "./PersonPicture";

type NameFormProps = {
  /** What it is, as only those of the same kind can be the same one. */
  label: string;
  /** What it's called now, which isn't offered again. */
  name?: string | null;
  /** Somebody only wants to correct the name. */
  isCorrecting?: boolean;
  isBusy: boolean;
  /** Whether typing goes into the field right away. */
  hasFocus?: boolean;
  onSave: (name: string) => void;
};

/** Type in a name, or choose somebody who's known already. */
export default function NameForm({
  label,
  name,
  isCorrecting = false,
  isBusy,
  hasFocus = false,
  onSave,
}: NameFormProps) {
  const { t } = useTranslation(["components/names", "common"]);
  const timeText = useTimeText();
  const { names: known } = useKnownNames(label);
  const initial = (isCorrecting && name) || "";
  const [text, setText] = useState(initial);
  const fieldId = useId();
  const wanted = text === initial ? "" : text.trim().toLowerCase();
  const shown = known.filter(
    (other) => other.name !== name && other.name.toLowerCase().includes(wanted),
  );

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    const typed = text.trim();

    if (typed) {
      const same = known.find(
        (other) => other.name !== name && isSameName(other.name, typed),
      );
      onSave(same?.name ?? typed);
    }
  };

  return (
    <>
      <form className="flex flex-col gap-1.5" onSubmit={onSubmit}>
        <label htmlFor={fieldId} className="text-sm">
          {t(isCorrecting ? "name" : "newName")}
        </label>
        <div className="flex gap-2">
          <Input
            id={fieldId}
            className="h-10 min-w-0 flex-1 text-base md:text-sm"
            value={text}
            maxLength={100}
            autoComplete="off"
            autoFocus={hasFocus}
            onChange={(event) => setText(event.target.value)}
          />
          <Button
            className="h-10"
            variant="select"
            type="submit"
            disabled={!text.trim() || text.trim() === name || isBusy}
          >
            {t("button.save", { ns: "common" })}
          </Button>
        </div>
      </form>
      {shown.length > 0 && (
        <div className="flex flex-col gap-1">
          {isCorrecting && <p className="text-sm">{t("person.others")}</p>}
          <ul className="-mx-2 flex flex-col" aria-label={t("known")}>
            {shown.map((person) => (
              <li key={person.name}>
                <button
                  className="flex min-h-12 w-full items-center gap-3 rounded-lg px-2 py-1.5 text-left transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-selected [@media(hover:hover)]:hover:bg-secondary"
                  disabled={isBusy}
                  onClick={() => onSave(person.name)}
                >
                  <PersonPicture person={person} className="size-9" />
                  <span className="min-w-0">
                    <span className="block truncate text-sm font-medium">
                      {person.name}
                    </span>
                    <span className="block truncate text-xs text-muted-foreground">
                      {person.last_seen
                        ? t("lastSeen", {
                            day: timeText(person.last_seen, "day"),
                            time: timeText(person.last_seen, "minute"),
                          })
                        : t("notSeen")}
                    </span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </>
  );
}
