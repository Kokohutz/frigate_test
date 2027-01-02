import { useTranslation } from "react-i18next";
import ToggleChips from "@/components/input/ToggleChips";
import { useLooksText } from "@/hooks/use-looks-text";
import { keepLooks, type LookGroup, LOOKS } from "@/lib/looks";

/** About the color of such cars, as the word alone takes longer to find. */
const SWATCHES: Record<string, string> = {
  black: "#18181b",
  white: "#fafafa",
  gray: "#8b8b93",
  red: "#dc2626",
  blue: "#2563eb",
  green: "#15803d",
  yellow: "#facc15",
  orange: "#f97316",
  brown: "#7c4a21",
  purple: "#7e22ce",
  pink: "#f472b6",
};

type LooksChipsProps = {
  groups: LookGroup[];
  chosen: string[];
  onChange: (chosen: string[]) => void;
};

/** Which colors, types of vehicles and animals it may be. */
export default function LooksChips({
  groups,
  chosen,
  onChange,
}: LooksChipsProps) {
  const { t } = useTranslation(["components/looks"]);
  const { lookText } = useLooksText();

  return (
    <div className="flex flex-col gap-4">
      {groups.map((group) => {
        const title = t(`groups.${group}`);
        const own = keepLooks(chosen, [group]);

        return (
          <div key={group} className="flex flex-col gap-2">
            <div className="text-sm text-muted-foreground">{title}</div>
            <ToggleChips
              label={title}
              options={LOOKS[group].map((look: string) => ({
                value: look,
                text: lookText(look),
                icon: group === "vehicle_color" && (
                  <span
                    className="size-3 shrink-0 rounded-full border border-muted-foreground/60"
                    style={{ backgroundColor: SWATCHES[look] }}
                    aria-hidden
                  />
                ),
              }))}
              chosen={own}
              onChange={(looks) =>
                onChange([
                  ...chosen.filter((look) => !own.includes(look)),
                  ...looks,
                ])
              }
            />
          </div>
        );
      })}
    </div>
  );
}
