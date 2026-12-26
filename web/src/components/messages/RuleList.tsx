import { useState } from "react";
import { FaTriangleExclamation } from "react-icons/fa6";
import { Switch } from "@/components/ui/switch";
import type { RuleText } from "@/hooks/use-rule-text";
import { findIssues } from "@/lib/messages/rules";
import { cn } from "@/lib/utils";
import type { CameraConfig } from "@/types/frigateConfig";
import type { MessageRule, MessagesStatus } from "@/types/messages";
import ChannelIcon from "./ChannelIcon";
import RuleIcon from "./RuleIcon";

type RuleListProps = {
  rules: MessageRule[];
  cameras: CameraConfig[];
  status?: MessagesStatus;
  text: RuleText;
  onOpen: (rule: MessageRule) => void;
  onEnabled: (rule: MessageRule, isEnabled: boolean) => Promise<void>;
};

/** What people want to be told about. */
export default function RuleList({
  rules,
  cameras,
  status,
  text,
  onOpen,
  onEnabled,
}: RuleListProps) {
  // it can take a second until it's saved
  const [changing, setChanging] = useState<MessageRule | null>(null);

  const change = (rule: MessageRule, isEnabled: boolean) => {
    setChanging(rule);
    onEnabled(rule, isEnabled).finally(() => setChanging(null));
  };

  return (
    <ul className="divide-y divide-border">
      {rules.map((rule) => {
        const isChanging = rule.name === changing?.name;
        const isOn = isChanging ? !changing.enabled : rule.enabled;
        const [issue] = isOn ? findIssues(rule, cameras, status) : [];

        return (
          <li
            key={rule.name}
            className="flex items-center gap-4 py-3 first:pt-0 last:pb-0"
          >
            <button
              data-rule={rule.name}
              className={cn(
                "group flex min-w-0 flex-1 items-start gap-3 rounded-md text-left",
                "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-4 focus-visible:ring-offset-secondary",
              )}
              onClick={() => onOpen(rule)}
            >
              <RuleIcon
                rule={rule}
                className={cn(
                  "mt-0.5 size-5 shrink-0",
                  isOn ? "text-selected" : "text-muted-foreground",
                )}
              />
              <span className="flex min-w-0 flex-col gap-0.5 text-sm">
                <span
                  className={cn(
                    "font-medium [overflow-wrap:anywhere] group-hover:underline",
                    isOn ? "text-primary" : "text-muted-foreground",
                  )}
                >
                  {rule.name}
                </span>
                <Summary rule={rule} text={text} />
                {issue && (
                  <span className="flex items-start gap-1.5">
                    <FaTriangleExclamation
                      aria-hidden
                      className="mt-0.5 size-3.5 shrink-0 text-yellow-500"
                    />
                    <span className="text-pretty">{text.issueText(issue)}</span>
                  </span>
                )}
              </span>
            </button>
            <Switch
              aria-label={rule.name}
              checked={isOn}
              disabled={isChanging}
              onCheckedChange={(isEnabled) => change(rule, isEnabled)}
            />
          </li>
        );
      })}
    </ul>
  );
}

/** What's special about a rule, and where its messages go. */
function Summary({ rule, text }: { rule: MessageRule; text: RuleText }) {
  return (
    <span className="text-muted-foreground">
      {text.describe(rule).join(" · ")}
      {rule.channels.length > 0 && (
        <>
          {" · "}
          {/* they stay together as long as there's room */}
          <span className="inline-block">
            {rule.channels.map((channel) => (
              <span key={channel} className="mr-1.5 inline-block align-[-2px]">
                <ChannelIcon channel={channel} className="size-3.5" />
                <span className="sr-only">{text.channelText(channel)}</span>
              </span>
            ))}
          </span>
        </>
      )}
    </span>
  );
}
