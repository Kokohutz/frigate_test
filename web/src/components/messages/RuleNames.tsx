import { type KeyboardEvent, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuX } from "react-icons/lu";
import useSWR from "swr";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import type { FaceLibraryData } from "@/types/face";
import type { FrigateConfig } from "@/types/frigateConfig";

type RuleNamesProps = {
  config: FrigateConfig;
  names: string[];
  onChange: (names: string[]) => void;
};

/** The people and vehicles that a rule is about, if it's not about all of them. */
export default function RuleNames({ config, names, onChange }: RuleNamesProps) {
  const { t } = useTranslation(["views/messages", "common"]);
  const id = useId();
  const [entered, setEntered] = useState("");
  const known = useKnownNames(config);

  const isIn = (name: string) =>
    names.some((other) => other.toLowerCase() === name.toLowerCase());

  const add = () => {
    const name = entered.trim();
    setEntered("");

    if (name && !isIn(name)) {
      onChange([...names, name]);
    }
  };

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-col gap-1">
        <Label htmlFor={id}>{t("names.title")}</Label>
        <p id={`${id}-desc`} className="text-sm text-muted-foreground">
          {t("names.desc")}
        </p>
      </div>
      <div className="flex max-w-md gap-2">
        <Input
          id={id}
          list={`${id}-known`}
          aria-describedby={`${id}-desc`}
          autoComplete="off"
          placeholder={t("names.placeholder")}
          value={entered}
          onChange={(event) => setEntered(event.target.value)}
          onKeyDown={(event: KeyboardEvent) => {
            if (event.key === "Enter") {
              event.preventDefault();
              add();
            }
          }}
          // nobody should have to know that there's a button
          onBlur={add}
        />
        <datalist id={`${id}-known`}>
          {known
            .filter((name) => !isIn(name))
            .map((name) => (
              <option key={name} value={name} />
            ))}
        </datalist>
        <Button
          type="button"
          className="h-10 shrink-0"
          variant="outline"
          size="sm"
          disabled={!entered.trim()}
          onClick={add}
        >
          {t("button.add", { ns: "common" })}
        </Button>
      </div>
      {names.length > 0 && (
        <ul className="flex flex-wrap gap-2">
          {names.map((name) => (
            <li
              key={name}
              className="flex h-9 items-center gap-1 rounded-md border border-selected bg-selected/15 pl-3 text-sm font-medium text-primary"
            >
              <span className="[overflow-wrap:anywhere]">{name}</span>
              <button
                type="button"
                className="flex size-9 items-center justify-center rounded-md text-muted-foreground hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                aria-label={t("names.remove", { name })}
                onClick={() =>
                  onChange(names.filter((other) => other !== name))
                }
              >
                <LuX aria-hidden className="size-4" />
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

const ONCE = { revalidateOnFocus: false };

/** Everybody that Frigate has recognized before, or could recognize. */
function useKnownNames(config: FrigateConfig): string[] {
  const { data: seen } = useSWR<string[]>(
    ["sub_labels", { split_joined: 1 }],
    ONCE,
  );
  const { data: plates } = useSWR<string[]>(
    ["recognized_license_plates", { split_joined: 1 }],
    ONCE,
  );
  const { data: faces } = useSWR<FaceLibraryData>(
    config.face_recognition.enabled ? "faces" : null,
    ONCE,
  );

  return [
    ...new Set([
      ...Object.keys(faces ?? {}).filter((name) => name !== "train"),
      ...(seen ?? []),
      ...(plates ?? []),
    ]),
  ].sort((a, b) => a.localeCompare(b));
}
