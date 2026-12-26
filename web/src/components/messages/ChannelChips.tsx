import ToggleChips from "@/components/input/ToggleChips";
import type { RuleText } from "@/hooks/use-rule-text";
import { type Channel, CHANNELS } from "@/types/messages";
import ChannelIcon from "./ChannelIcon";

type ChannelChipsProps = {
  /** What's sent there, for screen readers. */
  label: string;
  chosen: Channel[];
  onChange: (chosen: Channel[]) => void;
  text: RuleText;
  disabled?: boolean;
};

/** Where messages go. */
export default function ChannelChips({
  label,
  chosen,
  onChange,
  text,
  disabled,
}: ChannelChipsProps) {
  return (
    <ToggleChips
      label={label}
      options={CHANNELS.map((channel) => ({
        value: channel,
        text: text.channelText(channel),
        icon: <ChannelIcon channel={channel} className="size-4 shrink-0" />,
      }))}
      chosen={chosen}
      onChange={onChange}
      disabled={disabled}
    />
  );
}
