import { useTranslation } from "react-i18next";
import type { RuleText } from "@/hooks/use-rule-text";
import type { Channel } from "@/types/messages";
import { formatList } from "@/utils/stringUtil";
import Hint from "./Hint";

type BlockedHintProps = {
  /** The chosen ones that local mode blocks. */
  channels: Channel[];
  text: RuleText;
};

/** Says where nothing arrives as long as local mode is on. */
export default function BlockedHint({ channels, text }: BlockedHintProps) {
  const { t } = useTranslation(["views/messages"]);

  return (
    channels.length > 0 && (
      <Hint isWarning>
        {t("channels.blocked", {
          channels: formatList(channels.map(text.channelText)),
        })}
      </Hint>
    )
  );
}
