import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import useSWR from "swr";
import { useRestart } from "@/api/ws";
import RestartDialog from "@/components/overlay/dialog/RestartDialog";
import CostsCard from "@/components/tune-up/CostsCard";
import ResultsCard from "@/components/tune-up/ResultsCard";
import SavingsCard from "@/components/tune-up/SavingsCard";
import ServerCard from "@/components/tune-up/ServerCard";
import { useTuneUpActions } from "@/components/tune-up/useTuneUpActions";
import { Skeleton } from "@/components/ui/skeleton";
import type { TuneUp } from "@/types/tuneUp";

// there are new numbers every 15 seconds
const REFRESH_INTERVAL = 10_000;

type TuneUpMetricsProps = {
  setLastUpdated: (last: number) => void;
  isActive: boolean;
};

/** What takes the server's CPU time, and how to save some of it. */
export default function TuneUpMetrics({
  setLastUpdated,
  isActive,
}: TuneUpMetricsProps) {
  const { t } = useTranslation(["views/system"]);
  const { data: tuneUp, error } = useSWR<TuneUp>("tune_up", {
    refreshInterval: isActive ? REFRESH_INTERVAL : 0,
  });
  const { send: sendRestart } = useRestart();
  const [isAskedToRestart, setIsAskedToRestart] = useState(false);
  const askToRestart = useCallback(() => setIsAskedToRestart(true), []);
  const actions = useTuneUpActions(askToRestart);

  const updatedAt = tuneUp?.updated_at;

  useEffect(() => {
    if (isActive && updatedAt) {
      setLastUpdated(updatedAt);
    }
  }, [isActive, updatedAt, setLastUpdated]);

  const server = tuneUp?.server;

  return (
    <div className="scrollbar-container mt-4 size-full overflow-y-auto">
      {!tuneUp || !server ? (
        <>
          {(tuneUp || error) && (
            <p className="mb-3 px-1 text-sm text-muted-foreground">
              {t(tuneUp ? "tuneUp.starting" : "tuneUp.error")}
            </p>
          )}
          {!error && <Placeholder />}
        </>
      ) : (
        // on a phone, what can be done comes before the details
        <div className="grid grid-cols-1 gap-2 lg:grid-cols-2 lg:items-start xl:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
          <div className="contents lg:flex lg:flex-col lg:gap-2">
            <div className="order-1">
              <ServerCard tuneUp={tuneUp} server={server} />
            </div>
            <div className="order-4">
              <CostsCard tuneUp={tuneUp} server={server} />
            </div>
          </div>
          <div className="contents lg:flex lg:flex-col lg:gap-2">
            <div className="order-2">
              <SavingsCard tuneUp={tuneUp} server={server} actions={actions} />
            </div>
            {tuneUp.changes.length > 0 && (
              <div className="order-3">
                <ResultsCard
                  tuneUp={tuneUp}
                  server={server}
                  actions={actions}
                  onRestart={askToRestart}
                />
              </div>
            )}
          </div>
        </div>
      )}
      <RestartDialog
        isOpen={isAskedToRestart}
        onClose={() => setIsAskedToRestart(false)}
        onRestart={() => sendRestart("restart")}
      />
    </div>
  );
}

function Placeholder() {
  return (
    <div className="grid grid-cols-1 gap-2 lg:grid-cols-2 xl:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
      <div className="flex flex-col gap-2">
        <Skeleton className="h-48 w-full rounded-lg md:rounded-2xl" />
        <Skeleton className="h-64 w-full rounded-lg md:rounded-2xl" />
      </div>
      <Skeleton className="h-80 w-full rounded-lg md:rounded-2xl" />
    </div>
  );
}
