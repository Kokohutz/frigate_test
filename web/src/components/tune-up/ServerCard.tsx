import { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { FaTriangleExclamation } from "react-icons/fa6";
import CopyableCode from "@/components/CopyableCode";
import { MetricsCard } from "@/components/card/MetricsCard";
import { useDocDomain } from "@/hooks/use-doc-domain";
import type { ServerLoad, TuneUp } from "@/types/tuneUp";
import { formatShare } from "@/utils/tuneUp";
import { CostBar, CostPart, Swatch } from "./CostBar";

const LARGER_SHARE = `services:
  frigate:
    cpu_shares: 2048`;

const SHARE_GUIDE = "/configuration/cpu_saver#giving-frigate-a-larger-share";

// percent of the time that something has to go on to be worth mentioning
const MIN_TROUBLE = 5;
// percent of the server that other programs take if they are the reason for it
const MIN_CROWD = 15;

type ServerCardProps = {
  tuneUp: TuneUp;
  server: ServerLoad;
};

/** What takes the time of the server's CPU: Frigate, or something else. */
export default function ServerCard({ tuneUp, server }: ServerCardProps) {
  const { t, i18n } = useTranslation(["views/system"]);
  const { cores, limit, total, frigate } = server;
  const format = (cost: number) => formatShare(cost / cores, i18n.language);
  const minutes = Math.max(1, Math.round(tuneUp.minutes));

  const cameras = Object.values(tuneUp.cameras);
  const [video, look, follow] = (["video", "look", "follow"] as const).map(
    (part) => cameras.reduce((sum, camera) => sum + camera[part], 0),
  );
  const costs: [CostPart, number, string][] = [
    ["video", video, t("tuneUp.part.video")],
    ["look", look, t("tuneUp.part.look")],
    ["follow", follow, t("tuneUp.part.follow")],
    [
      "rest",
      Math.max(0, frigate - video - look - follow),
      t("tuneUp.part.rest"),
    ],
    ["others", Math.max(0, total - frigate), t("tuneUp.part.others")],
    ["free", Math.max(0, 100 * cores - total), t("tuneUp.part.free")],
  ];

  return (
    <MetricsCard title={t("tuneUp.server.title")}>
      <p className="flex items-baseline gap-1.5" data-testid="frigate-share">
        <span className="text-3xl font-semibold text-primary">
          {format(frigate)}
        </span>
        <span className="text-sm text-muted-foreground">
          {t("tuneUp.server.frigate")}
        </span>
      </p>
      <CostBar
        className="mt-3 h-3"
        costs={costs
          .filter(([part]) => part !== "free")
          .map(([part, cost]) => [part, cost])}
        max={100 * cores}
      />
      <ul
        className="mt-3 grid grid-cols-[repeat(auto-fit,minmax(9.75rem,1fr))] gap-x-6 gap-y-1.5 text-sm sm:grid-cols-3 lg:grid-cols-2"
        data-testid="server-parts"
      >
        {costs.map(([part, cost, name]) => (
          <li key={part} className="flex items-center gap-2">
            <Swatch part={part} />
            <span className="min-w-0 truncate">{name}</span>
            <span className="ml-auto tabular-nums">{format(cost)}</span>
          </li>
        ))}
      </ul>
      <p className="mt-3 text-xs text-muted-foreground">
        {[
          t("tuneUp.server.cores", { count: cores }),
          ...(limit < cores
            ? [t("tuneUp.server.limited", { count: limit })]
            : []),
          t("tuneUp.server.period", { count: minutes }),
        ].join(" · ")}
      </p>
      <Trouble server={server} />
    </MetricsCard>
  );
}

/** What to do if Frigate gets less time than it needs. */
function Trouble({ server }: { server: ServerLoad }) {
  const { t, i18n } = useTranslation(["views/system"]);
  const { getLocaleDocUrl } = useDocDomain();
  const { cores, limit, held_back, short_pct, total, frigate } = server;

  if (held_back >= MIN_TROUBLE) {
    return (
      <Warning>
        {t("tuneUp.server.heldBack", {
          count: limit,
          share: formatShare(held_back, i18n.language),
        })}
      </Warning>
    );
  }

  if (short_pct < MIN_TROUBLE) {
    return null;
  }

  const share = formatShare(short_pct, i18n.language);

  if ((total - frigate) / cores < MIN_CROWD) {
    return <Warning>{t("tuneUp.server.overloaded", { share })}</Warning>;
  }

  return (
    <Warning>
      <p>{t("tuneUp.server.crowded", { share })}</p>
      <CopyableCode
        className="mt-2"
        code={LARGER_SHARE}
        label="docker-compose.yml"
      />
      <a
        className="mt-2 inline-block text-primary-variant underline underline-offset-4 hover:text-primary"
        href={getLocaleDocUrl(SHARE_GUIDE)}
        target="_blank"
        rel="noreferrer"
      >
        {t("tuneUp.server.shareGuide")}
      </a>
    </Warning>
  );
}

function Warning({ children }: { children: ReactNode }) {
  return (
    <div
      className="mt-4 flex gap-2 text-pretty text-sm"
      data-testid="server-trouble"
    >
      <FaTriangleExclamation
        className="mt-0.5 size-4 shrink-0 text-yellow-500"
        aria-hidden
      />
      <div className="min-w-0 max-w-prose flex-1">{children}</div>
    </div>
  );
}
