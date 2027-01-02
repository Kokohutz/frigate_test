import { type ReactNode, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { IconType } from "react-icons";
import { LuImageOff, LuSearchX, LuWifiOff } from "react-icons/lu";
import { Link } from "react-router-dom";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import { usePictureSearch } from "@/hooks/use-picture-search";

/** What keeps words, or a picture, from finding others. */
export type WordSearchProblem =
  /** This device turns the words into numbers. */
  | "preparing"
  /** It couldn't do that. */
  | "failed"
  /** Nobody knows yet what the picture shows that others should look like. */
  | "notLookedAt";

/** Only then it's the download that takes so long, in milliseconds. */
const LONG = 1500;

type WordSearchStateProps = {
  problem: WordSearchProblem | null;
  /** What somebody searches for. */
  query: string;
  retry: () => void;
};

/** Shown instead of results, while there are none or if nothing fits. */
export default function WordSearchState({
  problem,
  query,
  retry,
}: WordSearchStateProps) {
  const { t } = useTranslation(["views/explore", "common"]);

  switch (problem) {
    case "preparing":
      return <Preparing />;
    case "failed":
      return (
        <Message icon={LuWifiOff} title={t("wordSearch.failed")}>
          <p>{t("wordSearch.failedHint")}</p>
          <Button className="mt-2" size="sm" variant="select" onClick={retry}>
            {t("button.retry", { ns: "common" })}
          </Button>
        </Message>
      );
    case "notLookedAt":
      return (
        <Message icon={LuImageOff} title={t("wordSearch.notLookedAt")}>
          <p>{t("wordSearch.notLookedAtHint")}</p>
          <Waiting />
        </Message>
      );
    default:
      return (
        <Message icon={LuSearchX} title={t("wordSearch.nothing", { query })}>
          <p>{t("wordSearch.nothingHint")}</p>
          <Waiting />
        </Message>
      );
  }
}

function Message({
  icon: Icon,
  title,
  children,
}: {
  icon: IconType;
  title: string;
  children: ReactNode;
}) {
  return (
    <div
      className="m-auto flex max-w-sm flex-col items-center gap-2 px-4 py-10 text-center text-sm text-muted-foreground"
      role="status"
    >
      <Icon className="mb-2 size-10" aria-hidden />
      <p className="max-w-full text-pretty break-words text-base font-medium text-primary">
        {title}
      </p>
      {children}
    </div>
  );
}

function Preparing() {
  const { t } = useTranslation(["views/explore"]);
  const [isLong, setIsLong] = useState(false);

  useEffect(() => {
    const timer = window.setTimeout(() => setIsLong(true), LONG);
    return () => window.clearTimeout(timer);
  }, []);

  return (
    <div
      className="m-auto flex max-w-sm flex-col items-center gap-2 px-4 py-10 text-center text-sm text-muted-foreground"
      role="status"
    >
      <ActivityIndicator className="mb-2" />
      <p className="text-base font-medium text-primary">
        {t("wordSearch.preparing")}
      </p>
      {/* keeps its place, so that nothing moves */}
      <p className={isLong ? undefined : "invisible"}>
        {t("wordSearch.firstTime")}
      </p>
    </div>
  );
}

/** How many pictures could still fit, for those who can do something about it. */
function Waiting() {
  const { t, i18n } = useTranslation(["views/explore"]);
  const state = usePictureSearch();

  if (!state?.waiting) {
    return null;
  }

  return (
    <p className="tabular-nums">
      {t("wordSearch.waiting", {
        count: state.waiting,
        number: state.waiting.toLocaleString(i18n.language),
      })}{" "}
      <Link
        className="whitespace-nowrap rounded-sm text-primary underline underline-offset-4 outline-none focus-visible:ring-2 focus-visible:ring-selected"
        to="/settings?page=globalPictureSearch"
      >
        {t("wordSearch.settings")}
      </Link>
    </p>
  );
}
