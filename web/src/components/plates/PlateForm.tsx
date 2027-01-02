import { type FormEvent, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

/** As many characters as the server takes, with what somebody may type in between. */
const MAX_LENGTH = 20;

type PlateFormProps = {
  label: string;
  /** What it says so far. */
  plate?: string;
  /** What the button does. */
  button: string;
  isBusy: boolean;
  hasFocus?: boolean;
  onSave: (plate: string) => void;
};

/** Type in what a plate says. */
export default function PlateForm({
  label,
  plate = "",
  button,
  isBusy,
  hasFocus = false,
  onSave,
}: PlateFormProps) {
  const { t } = useTranslation(["views/plates"]);
  const [text, setText] = useState(plate);
  const id = useId();

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();

    if (text.trim()) {
      onSave(text.trim());
    }
  };

  return (
    <form className="flex flex-col gap-1.5" onSubmit={onSubmit}>
      <label htmlFor={id} className="text-pretty text-sm">
        {label}
      </label>
      <div className="flex gap-2">
        <Input
          id={id}
          className="h-10 min-w-0 flex-1 font-mono text-base uppercase tracking-wider placeholder:normal-case placeholder:tracking-normal md:text-sm"
          value={text}
          maxLength={MAX_LENGTH}
          autoComplete="off"
          autoCapitalize="characters"
          spellCheck={false}
          autoFocus={hasFocus}
          placeholder={t("example")}
          onChange={(event) => setText(event.target.value)}
        />
        <Button
          className="h-10"
          variant="select"
          type="submit"
          disabled={!text.trim() || isBusy}
        >
          {button}
        </Button>
      </div>
    </form>
  );
}
