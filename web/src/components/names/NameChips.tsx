import { memo } from "react";
import { useTranslation } from "react-i18next";
import { LuUser, LuUserX } from "react-icons/lu";
import FilterChip from "@/components/paths/FilterChip";
import { NOBODY } from "@/lib/paths/names";

type NameChipsProps = {
  counts: [name: string, count: number][];
  /** Those that are shown, all of them if there are none. */
  chosen: string[];
  onChange: (chosen: string[]) => void;
};

/** Who was there, to see only where one of them went. */
function NameChips({ counts, chosen, onChange }: NameChipsProps) {
  const { t } = useTranslation(["components/names"]);
  // one that's chosen stays, even if they weren't there at that time
  const names = [
    ...counts,
    ...chosen
      .filter((name) => !counts.some(([other]) => other === name))
      .map((name) => [name, 0] as const),
  ];

  if (!names.some(([name]) => name !== NOBODY) && !chosen.length) {
    return null;
  }

  return (
    <div
      className="flex flex-wrap gap-1"
      role="group"
      aria-label={t("filter.title")}
    >
      {names.map(([name, count]) => {
        const isChosen = chosen.includes(name);
        const Icon = name === NOBODY ? LuUserX : LuUser;

        return (
          <FilterChip
            key={name}
            icon={<Icon className="size-4 shrink-0" />}
            text={name === NOBODY ? t("filter.nobody") : name}
            count={count}
            isChosen={isChosen}
            isShown={isChosen || chosen.length === 0}
            onClick={() =>
              onChange(
                isChosen
                  ? chosen.filter((other) => other !== name)
                  : [...chosen, name],
              )
            }
          />
        );
      })}
    </div>
  );
}

export default memo(NameChips);
