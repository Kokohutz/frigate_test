import { useEffect, useState, useSyncExternalStore } from "react";
import { isMobile } from "react-device-detect";
import { useTranslation } from "react-i18next";
import { LuRefreshCw } from "react-icons/lu";
import { useIsWsConnected } from "@/api/ws";
import { Button } from "@/components/ui/button";
import { pageVersion } from "@/lib/pageVersion";
import { cn } from "@/lib/utils";

/** Asks for a reload when Frigate was updated while this page was open. */
export default function OutdatedPage() {
  const { t } = useTranslation(["common"]);
  const isConnected = useIsWsConnected();
  const isOutdated = useSyncExternalStore(
    pageVersion.subscribe,
    pageVersion.getIsOutdated,
  );
  const [isLater, setIsLater] = useState(false);

  // an update always interrupts the connection
  useEffect(() => {
    if (isConnected) {
      void pageVersion.check();
    }
  }, [isConnected]);

  if (!isOutdated || isLater) {
    return null;
  }

  return (
    <div
      role="status"
      data-testid="outdated-page"
      className={cn(
        "fixed inset-x-3 z-50 mx-auto flex max-w-md flex-wrap items-center justify-between gap-x-4 gap-y-2 rounded-lg border border-secondary bg-background_alt px-4 py-3 text-sm text-primary shadow-lg",
        isMobile
          ? "bottom-[calc(4rem+env(safe-area-inset-bottom))] md:bottom-[calc(5rem+env(safe-area-inset-bottom))]"
          : "bottom-12",
      )}
    >
      <p className="min-w-0 flex-1 basis-48 text-pretty">
        {t("outdatedPage.description")}
      </p>
      <div className="flex gap-2">
        <Button size="sm" variant="ghost" onClick={() => setIsLater(true)}>
          {t("outdatedPage.later")}
        </Button>
        <Button
          size="sm"
          variant="select"
          className="gap-2"
          onClick={() => window.location.reload()}
        >
          <LuRefreshCw className="size-4" aria-hidden />
          {t("button.reload")}
        </Button>
      </div>
    </div>
  );
}
