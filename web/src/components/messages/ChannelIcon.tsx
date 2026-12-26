import type { IconType } from "react-icons";
import { FaDiscord, FaSlack, FaTelegram } from "react-icons/fa";
import { LuBellRing, LuWebhook } from "react-icons/lu";
import { SiNtfy } from "react-icons/si";
import type { Channel } from "@/types/messages";

const ICONS: Record<Channel, IconType> = {
  push: LuBellRing,
  telegram: FaTelegram,
  discord: FaDiscord,
  slack: FaSlack,
  ntfy: SiNtfy,
  webhook: LuWebhook,
};

type ChannelIconProps = {
  channel: Channel;
  className?: string;
};

export default function ChannelIcon({ channel, className }: ChannelIconProps) {
  const Icon = ICONS[channel];
  return <Icon aria-hidden className={className} />;
}
