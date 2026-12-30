import { type FormEvent, type ReactNode, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuSearch } from "react-icons/lu";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { useModelSearch } from "@/hooks/use-model-search";
import {
  type FoundModel,
  MODEL_SITES,
  type ModelSite,
} from "@/types/modelLibrary";
import ProblemText from "./ProblemText";

const IDEAS = [
  "fire",
  "helmet",
  "weapon",
  "plate",
  "package",
  "wildlife",
  "drone",
  "fall",
] as const;

type ModelSearchProps = {
  hasLogin: Record<ModelSite, boolean>;
  renderLogin: (
    site: ModelSite,
    onSaved: () => void,
    isOptional?: boolean,
  ) => ReactNode;
  renderModel: (model: FoundModel) => ReactNode;
};

/** Looks for models on one of the sites. */
export default function ModelSearch({
  hasLogin,
  renderLogin,
  renderModel,
}: ModelSearchProps) {
  const { t } = useTranslation(["views/modelLibrary"]);
  const id = useId();
  const [site, setSite] = useState<ModelSite>("huggingface");
  const [words, setWords] = useState("");
  const { search, start, showMore } = useModelSearch();
  // it doesn't even answer to those that it doesn't know
  const needsLogin = site === "roboflow" && !hasLogin.roboflow;

  const run = (nextSite: ModelSite, nextWords: string) => {
    if (nextWords.trim() && (nextSite !== "roboflow" || hasLogin.roboflow)) {
      void start(nextSite, nextWords.trim());
    }
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    run(site, words);
  };

  const shown = search?.site === site && !needsLogin ? search : null;
  const siteName = t(`site.${site}`);

  return (
    <section className="flex flex-col gap-4">
      <h3 className="text-base font-semibold">{t("search.title")}</h3>
      <ToggleGroup
        type="single"
        size="sm"
        className="flex-wrap justify-start"
        aria-label={t("search.site")}
        value={site}
        onValueChange={(value) => {
          if (value) {
            setSite(value as ModelSite);
            run(value as ModelSite, words);
          }
        }}
      >
        {MODEL_SITES.map((name) => (
          <ToggleGroupItem key={name} value={name} className="h-10 px-3">
            {t(`site.${name}`)}
          </ToggleGroupItem>
        ))}
      </ToggleGroup>
      {needsLogin ? (
        renderLogin("roboflow", () => void start("roboflow", words))
      ) : (
        <form onSubmit={submit} className="flex max-w-2xl flex-col gap-3">
          <label htmlFor={id} className="text-sm font-medium">
            {t("search.label")}
          </label>
          <div className="-mt-1 flex gap-2">
            <Input
              id={id}
              type="search"
              className="text-md"
              placeholder={t("search.placeholder")}
              value={words}
              maxLength={100}
              onChange={({ target }) => setWords(target.value)}
            />
            <Button
              type="submit"
              variant="select"
              className="shrink-0 gap-2"
              disabled={!words.trim()}
            >
              <LuSearch aria-hidden className="size-4" />
              {t("search.button")}
            </Button>
          </div>
          <div
            role="group"
            aria-label={t("search.ideas")}
            className="flex flex-wrap gap-2"
          >
            {IDEAS.map((idea) => (
              <Button
                key={idea}
                type="button"
                size="sm"
                className="h-10 font-normal"
                onClick={() => {
                  const next = t(`ideaWords.${idea}`);
                  setWords(next);
                  run(site, next);
                }}
              >
                {t(`idea.${idea}`)}
              </Button>
            ))}
          </div>
        </form>
      )}
      {shown && (
        <div className="flex flex-col gap-3">
          {shown.models.length > 0 && (
            <ul className="divide-y divide-secondary-highlight border-y border-secondary-highlight">
              {shown.models.map(renderModel)}
            </ul>
          )}
          {shown.isBusy && (
            <p
              role="status"
              className="flex items-center gap-2 text-sm text-muted-foreground"
            >
              <ActivityIndicator size={16} />
              {t("search.searching", { site: siteName })}
            </p>
          )}
          {shown.problem && (
            <>
              <ProblemText problem={shown.problem} detail={shown.detail} />
              {shown.problem === "login" ? (
                renderLogin(site, () => run(site, shown.words))
              ) : (
                <Button
                  className="self-start"
                  onClick={() => run(site, shown.words)}
                >
                  {t("retry")}
                </Button>
              )}
              {shown.problem === "busy" &&
                site === "huggingface" &&
                !hasLogin.huggingface &&
                renderLogin(site, () => run(site, shown.words), true)}
            </>
          )}
          {!shown.isBusy && !shown.problem && shown.models.length === 0 && (
            <p role="status" className="max-w-prose text-pretty text-sm">
              {t("search.none", { site: siteName, words: shown.words })}
            </p>
          )}
          {shown.hasMore && (
            <Button className="self-start" onClick={showMore}>
              {t("search.more")}
            </Button>
          )}
        </div>
      )}
    </section>
  );
}
