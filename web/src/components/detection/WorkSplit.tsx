import { useTranslation } from "react-i18next";
import useSWR from "swr";
import { useBlockedDetectors } from "@/hooks/use-blocked-detectors";
import type { FrigateConfig } from "@/types/frigateConfig";
import { HelpingDevice } from "@/types/stats";
import { DEVICE_COLOR, SERVER_COLOR } from "@/utils/detectionUtil";

/** How much of the work is done by whom. The rows below tell the numbers. */
export function WorkSplit({
  serverRate,
  devices,
  total,
}: {
  serverRate: number;
  devices: HelpingDevice[];
  total: number;
}) {
  const { t } = useTranslation(["views/system"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  // then there may be a lot to look at
  const isBlocked = useBlockedDetectors().length > 0;
  // it doesn't mean that nothing moves if nobody can look
  const isWaiting =
    config?.browser_detection?.on_server === false && devices.length === 0;
  const share = Math.round((1 - serverRate / (total || 1)) * 100);

  return (
    <>
      <div
        className="mt-3 flex h-2 gap-0.5 overflow-hidden rounded-full bg-secondary"
        aria-hidden
        data-testid="work-split"
      >
        {total > 0 &&
          [
            ...devices.map(({ id, rate }) => ({
              id,
              rate,
              color: DEVICE_COLOR,
            })),
            { id: "server", rate: serverRate, color: SERVER_COLOR },
          ]
            .filter(({ rate }) => rate > 0)
            .map(({ id, rate, color }) => (
              <div
                key={id}
                className="min-w-1 basis-0 transition-[flex-grow] duration-200"
                // as shares, since less than 1 altogether wouldn't fill the bar
                style={{ flexGrow: rate / total, backgroundColor: color }}
              />
            ))}
      </div>
      {(total > 0 || (!isBlocked && !isWaiting)) && (
        <p className="mt-2 text-sm text-muted-foreground">
          {total === 0
            ? t("detection.now.quiet")
            : config?.browser_detection?.on_server === false
              ? t("detection.now.notOnServer")
              : devices.length > 0
                ? devices.some(({ is_rented }) => is_rented)
                  ? devices.length === 1
                    ? t("detection.now.shareOfRented", { share })
                    : t("detection.now.shareWithRented", { share })
                  : t("detection.now.share", { share })
                : t("detection.now.serverOnly")}
        </p>
      )}
    </>
  );
}
