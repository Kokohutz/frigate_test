import type { ComponentType, SVGProps } from "react";
import {
  LuBan,
  LuCarFront,
  LuCircleDot,
  LuMessageSquare,
  LuPawPrint,
  LuScanFace,
  LuSquareDashed,
  LuUser,
  LuVolume2,
} from "react-icons/lu";
import type { BlockKind } from "@/lib/builder/blocks";
import { cn } from "@/lib/utils";

const ICONS: Record<BlockKind, ComponentType<SVGProps<SVGSVGElement>>> = {
  people: LuUser,
  cars: LuCarFront,
  animals: LuPawPrint,
  sounds: LuVolume2,
  known: LuScanFace,
  zone: LuSquareDashed,
  ignore: LuBan,
  record: LuCircleDot,
  message: LuMessageSquare,
};

type BlockIconProps = { kind: BlockKind; className?: string };

export default function BlockIcon({ kind, className }: BlockIconProps) {
  const Icon = ICONS[kind];
  return <Icon aria-hidden className={cn("size-5 shrink-0", className)} />;
}
