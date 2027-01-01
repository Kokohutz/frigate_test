import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import useSWR from "swr";
import { Button } from "@/components/ui/button";
import type { HelpObstacle as Obstacle } from "@/hooks/use-help-obstacle";
import type { FrigateConfig } from "@/types/frigateConfig";

const DEVICE_SETTINGS = "/settings?page=systemBrowserDetection";

type HelpObstacleProps = {
  obstacle: Obstacle;
  letHelp: () => void;
};

/** Why this device doesn't do anything for the server, and what somebody can do about it. */
export default function HelpObstacle({ obstacle, letHelp }: HelpObstacleProps) {
  const { t } = useTranslation(["views/people"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });

  if (obstacle !== "unavailable") {
    return (
      <Trouble text={t(`recognition.obstacles.${obstacle}`)}>
        <Button size="sm" variant="select" onClick={letHelp}>
          {t("recognition.help")}
        </Button>
      </Trouble>
    );
  }

  return config?.browser_detection?.enabled ? (
    <Trouble text={t("recognition.obstacles.unavailable")} />
  ) : (
    <Trouble text={t("recognition.obstacles.disabled")}>
      <Button asChild size="sm">
        <Link to={DEVICE_SETTINGS}>{t("recognition.settings")}</Link>
      </Button>
    </Trouble>
  );
}

type TroubleProps = { text: string; children?: ReactNode };

/** What's wrong, with what helps next to it. */
export function Trouble({ text, children }: TroubleProps) {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
      <p className="min-w-0 flex-1 basis-48 text-pretty text-muted-foreground">
        {text}
      </p>
      {children}
    </div>
  );
}
