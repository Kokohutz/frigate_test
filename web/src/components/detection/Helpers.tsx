import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import HelpObstacle, { Trouble } from "@/components/detection/HelpObstacle";
import { Button } from "@/components/ui/button";
import type { HelpObstacle as Obstacle } from "@/hooks/use-help-obstacle";

type HelpersProps = {
  /** Whether this device is at work. */
  isWorking: boolean;
  /** How many other devices are. */
  others: number;
  isAtModal: boolean;
  /** What keeps this device from it. */
  obstacle:
    | Obstacle
    /** It only takes the time for it on the page with the people. */
    | "elsewhere"
    /** It has tried. */
    | "failed"
    | null;
  letHelp: () => void;
  retry: () => void;
};

/** Who looks at the pictures, or why nobody does. */
export default function Helpers({
  isWorking,
  others,
  isAtModal,
  obstacle,
  letHelp,
  retry,
}: HelpersProps) {
  const { t, i18n } = useTranslation(["views/people", "common"]);
  const names = [
    isWorking && t("recognition.lookers.device"),
    others > 0 && t("recognition.lookers.others", { count: others }),
    isAtModal && t("recognition.lookers.modal"),
  ].filter((name) => name !== false);

  if (names.length > 0) {
    const list = new Intl.ListFormat(i18n.language, { type: "conjunction" });
    return (
      <p className="text-muted-foreground">
        {t("recognition.lookers.now", { names: list.format(names) })}
      </p>
    );
  }

  switch (obstacle) {
    case "unavailable":
    case "off":
    case "battery":
    case "data":
      return <HelpObstacle obstacle={obstacle} letHelp={letHelp} />;
    case "elsewhere":
      return (
        <Trouble text={t("recognition.obstacles.elsewhere")}>
          <Button asChild size="sm">
            <Link to="/people">{t("recognition.toPeople")}</Link>
          </Button>
        </Trouble>
      );
    case "failed":
      return (
        <Trouble text={t("recognition.obstacles.failed")}>
          <Button size="sm" onClick={retry}>
            {t("button.retry", { ns: "common" })}
          </Button>
        </Trouble>
      );
    default:
      return (
        <p className="text-muted-foreground">
          {t("recognition.lookers.nobody")}
        </p>
      );
  }
}
