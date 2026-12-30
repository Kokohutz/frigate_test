import { FormEvent, ReactElement, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { baseUrl } from "@/api/baseUrl";
import PlatformAwareDialog from "@/components/overlay/dialog/PlatformAwareDialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useGiveName, useKnownNames } from "@/hooks/use-names";
import { useTimeText } from "@/hooks/use-time-text";
import { kindOf } from "@/lib/paths/kinds";
import { cn } from "@/lib/utils";

/** How many of the chosen ones are shown. */
const MAX_PICTURES = 5;

type NamePickerProps = {
  /** The tracked objects that are all the same one. */
  ids: string[];
  label: string;
  /** The name that they have now. */
  name?: string | null;
  /** What opens it. */
  children: ReactElement;
  onNamed?: (name: string) => void;
  onOpenChange?: (isOpen: boolean) => void;
};

/** Ask who it is: somebody who's known already, or somebody new. */
export default function NamePicker({
  ids,
  label,
  name,
  children,
  onNamed,
  onOpenChange,
}: NamePickerProps) {
  const [isOpen, setIsOpenHere] = useState(false);
  const setIsOpen = (isOpen: boolean) => {
    setIsOpenHere(isOpen);
    onOpenChange?.(isOpen);
  };

  return (
    <PlatformAwareDialog
      open={isOpen}
      onOpenChange={setIsOpen}
      trigger={children}
      contentClassName="scrollbar-container max-h-[70dvh] w-full overflow-y-auto p-4 md:w-80"
      content={
        <Content
          ids={ids}
          label={label}
          name={name}
          onNamed={(name) => {
            setIsOpen(false);
            onNamed?.(name);
          }}
        />
      }
    />
  );
}

function Content({
  ids,
  label,
  name,
  onNamed,
}: Omit<NamePickerProps, "children" | "onNamed" | "onOpenChange"> & {
  onNamed: (name: string) => void;
}) {
  const { t } = useTranslation(["components/names", "common"]);
  const timeText = useTimeText();
  const known = useKnownNames(label);
  const giveName = useGiveName();
  const [text, setText] = useState("");
  const [isSaving, setIsSaving] = useState(false);
  const fieldId = useId();
  const isPerson = kindOf(label) === "people";
  const others = known.filter((other) => other.name !== name);
  const wanted = text.trim().toLowerCase();
  const shown = others.filter((other) =>
    other.name.toLowerCase().includes(wanted),
  );

  const save = async (name: string) => {
    setIsSaving(true);

    if (await giveName(ids, name)) {
      onNamed(name);
    }

    setIsSaving(false);
  };
  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    const typed = text.trim();

    if (typed) {
      // the same person shouldn't become two because of a capital letter
      const same = known.find(({ name }) => name.toLowerCase() === wanted);
      void save(same?.name ?? typed);
    }
  };

  return (
    <div className="flex flex-col gap-3">
      <div>
        <h3 className="text-base font-medium">
          {t(isPerson ? "title.person" : "title.other")}
        </h3>
        <p className="text-sm text-muted-foreground">
          {ids.length > 1
            ? t("description.several", { count: ids.length })
            : name
              ? t("description.now", { name })
              : t("description.one")}
        </p>
      </div>
      <div className="flex gap-1.5">
        {ids.slice(0, MAX_PICTURES).map((id) => (
          <img
            key={id}
            className={cn(
              "rounded-md bg-secondary object-cover",
              ids.length > 1 ? "size-12" : "size-32",
            )}
            src={`${baseUrl}api/events/${id}/thumbnail.webp`}
            alt=""
          />
        ))}
      </div>
      <form className="flex flex-col gap-1.5" onSubmit={onSubmit}>
        <label htmlFor={fieldId} className="text-sm">
          {t("newName")}
        </label>
        <div className="flex gap-2">
          <Input
            id={fieldId}
            className="h-10 min-w-0 flex-1 text-base md:text-sm"
            value={text}
            maxLength={100}
            autoComplete="off"
            onChange={(event) => setText(event.target.value)}
          />
          <Button
            className="h-10"
            variant="select"
            type="submit"
            disabled={!text.trim() || isSaving}
          >
            {t("button.save", { ns: "common" })}
          </Button>
        </div>
      </form>
      {shown.length > 0 && (
        <ul className="-mx-2 flex flex-col" aria-label={t("known")}>
          {shown.map(({ name, last_id, last_seen }) => (
            <li key={name}>
              <button
                className="flex min-h-12 w-full items-center gap-3 rounded-lg px-2 py-1.5 text-left hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-selected"
                disabled={isSaving}
                onClick={() => void save(name)}
              >
                <img
                  className="size-9 shrink-0 rounded-full bg-secondary object-cover"
                  src={`${baseUrl}api/events/${last_id}/thumbnail.webp`}
                  alt=""
                  loading="lazy"
                />
                <span className="min-w-0">
                  <span className="block truncate text-sm font-medium">
                    {name}
                  </span>
                  <span className="block truncate text-xs text-muted-foreground">
                    {t("lastSeen", {
                      day: timeText(last_seen, "day"),
                      time: timeText(last_seen, "minute"),
                    })}
                  </span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {name && (
        <Button
          size="sm"
          variant="ghost"
          className="h-10 self-start px-2 text-danger"
          disabled={isSaving}
          onClick={() => void save("")}
        >
          {t("remove")}
        </Button>
      )}
    </div>
  );
}
