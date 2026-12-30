import { type FormEvent, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuExternalLink } from "react-icons/lu";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { ModelSite } from "@/types/modelLibrary";

const PAGES: Record<ModelSite, string> = {
  huggingface: "https://huggingface.co/settings/tokens",
  kaggle: "https://www.kaggle.com/settings/api",
  roboflow: "https://app.roboflow.com/settings/api",
};

type LoginFormProps = {
  site: ModelSite;
  /** It would work without, only not as often. */
  isOptional?: boolean;
  /** Called once it's saved. */
  onSaved: () => void;
  save: (site: ModelSite, login: string) => Promise<boolean>;
};

/** Asks for the login of a site, right where it's needed. */
export default function LoginForm({
  site,
  isOptional,
  onSaved,
  save,
}: LoginFormProps) {
  const { t } = useTranslation(["views/modelLibrary"]);
  const id = useId();
  const [login, setLogin] = useState("");
  const [isBusy, setIsBusy] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setIsBusy(true);
    const hasWorked = await save(site, login.trim());
    setIsBusy(false);

    if (hasWorked) {
      setLogin("");
      onSaved();
    }
  };

  return (
    <form
      onSubmit={(event) => void submit(event)}
      className="flex max-w-xl flex-col gap-2 text-sm"
    >
      <p className="text-pretty text-muted-foreground">
        {t(isOptional ? "login.moreOften" : `login.${site}`)}
      </p>
      <div className="flex flex-wrap items-baseline justify-between gap-x-4">
        <label htmlFor={id} className="font-medium">
          {t(`login.label.${site}`)}
        </label>
        <a
          href={PAGES[site]}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex items-center gap-1.5 text-primary-variant underline"
        >
          {t("login.get")}
          <LuExternalLink aria-hidden className="size-3" />
        </a>
      </div>
      <div className="flex flex-col gap-2 sm:flex-row">
        <Input
          id={id}
          type="password"
          autoComplete="off"
          value={login}
          onChange={({ target }) => setLogin(target.value)}
        />
        <Button
          type="submit"
          variant="select"
          className="shrink-0 gap-2"
          disabled={!login.trim() || isBusy}
        >
          {isBusy && <ActivityIndicator size={16} />}
          {t("login.save")}
        </Button>
      </div>
    </form>
  );
}
