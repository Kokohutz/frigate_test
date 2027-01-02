import {
  LuBell,
  LuFlag,
  LuPackage,
  LuUserRoundSearch,
  LuUserRoundX,
  LuVolume2,
} from "react-icons/lu";
import { isAboutPackages } from "@/lib/messages/rules";
import { hasPlate } from "@/lib/plates";
import type { MessageRule } from "@/types/messages";
import { getIconForLabel } from "@/utils/iconUtil";

type RuleIconProps = {
  rule: Pick<
    MessageRule,
    "nobody" | "only_unusual" | "objects" | "sounds" | "strangers"
  >;
  className?: string;
};

/** What a rule is about, at a glance. */
export default function RuleIcon({
  rule: { nobody, only_unusual, objects, sounds, strangers },
  className,
}: RuleIconProps) {
  if (nobody) {
    return <LuUserRoundX aria-hidden className={className} />;
  }

  if (only_unusual) {
    return <LuFlag aria-hidden className={className} />;
  }

  if (strangers && !objects.every(hasPlate)) {
    return <LuUserRoundSearch aria-hidden className={className} />;
  }

  if (sounds.length > 0) {
    return sounds.length === 1 ? (
      getIconForLabel(sounds[0], "audio", className)
    ) : (
      <LuVolume2 aria-hidden className={className} />
    );
  }

  if (objects.length > 1 && isAboutPackages({ objects })) {
    return <LuPackage aria-hidden className={className} />;
  }

  return objects.length === 1 ? (
    getIconForLabel(objects[0], "object", className)
  ) : (
    <LuBell aria-hidden className={className} />
  );
}
