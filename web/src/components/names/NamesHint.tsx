import { useTranslation } from "react-i18next";
import { LuUserPen, LuX } from "react-icons/lu";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { useKnownNames } from "@/hooks/use-names";
import { useStrangerCount } from "@/hooks/use-sightings";
import { useUserPersistence } from "@/hooks/use-user-persistence";
import { linkToPerson } from "@/lib/people";
import { cn } from "@/lib/utils";

/** Tells once that people can have names, until somebody has one. */
export default function NamesHint({ className }: { className?: string }) {
  const { t } = useTranslation(["components/names"]);
  const isAdmin = useIsAdmin();
  const [isKnown, setIsKnown, isLoaded] = useUserPersistence<boolean>(
    "names-hint-is-known",
    false,
  );
  const isWanted = isAdmin && isLoaded && !isKnown;
  const { names, isLoading, hasFailed } = useKnownNames("person", isWanted);
  const strangers = useStrangerCount(isWanted);

  if (!isWanted || isLoading || hasFailed || names.length > 0 || !strangers) {
    return null;
  }

  return (
    <div
      className={cn(
        "flex items-center gap-3 rounded-lg bg-secondary py-1.5 pl-3 pr-1.5 text-sm text-primary",
        className,
      )}
    >
      <LuUserPen className="size-4 shrink-0 max-sm:hidden" aria-hidden />
      <p className="min-w-0 flex-1 text-pretty">{t("hint.text")}</p>
      <Button asChild size="sm" variant="select" className="shrink-0">
        <Link to={linkToPerson(null)}>{t("hint.button")}</Link>
      </Button>
      <Button
        size="icon"
        variant="ghost"
        className="size-9 shrink-0"
        aria-label={t("hint.close")}
        title={t("hint.close")}
        onClick={() => setIsKnown(true)}
      >
        <LuX className="size-4" />
      </Button>
    </div>
  );
}
