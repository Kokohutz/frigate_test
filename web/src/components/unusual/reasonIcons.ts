import { IconType } from "react-icons";
import {
  LuCircleAlert,
  LuClockAlert,
  LuHourglass,
  LuMapPin,
} from "react-icons/lu";
import { UnusualReason } from "@/lib/unusual";

export const REASON_ICONS: Record<UnusualReason, IconType> = {
  kind: LuCircleAlert,
  time: LuClockAlert,
  place: LuMapPin,
  stay: LuHourglass,
};
