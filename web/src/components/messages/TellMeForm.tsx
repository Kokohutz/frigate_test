import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { useMessages } from "@/hooks/use-messages";
import { useRulePreview } from "@/hooks/use-rule-preview";
import { useRuleText } from "@/hooks/use-rule-text";
import { handOver } from "@/lib/messages/handover";
import {
  findMissing,
  getUsualChannels,
  makeUnique,
  placeKindOf,
  TOO_MANY,
} from "@/lib/messages/rules";
import { getNewTimezone } from "@/lib/messages/timezone";
import type { MessageRule } from "@/types/messages";
import { getErrorMessage } from "@/utils/errorUtil";
import BlockedHint from "./BlockedHint";
import ChannelChips from "./ChannelChips";
import Hint from "./Hint";
import RecognitionHint from "./RecognitionHint";
import RuleHours from "./RuleHours";
import SoundHint from "./SoundHint";

type TellMeFormProps = {
  rule: MessageRule;
  onDone: () => void;
};

/** The two things to decide about a rule that's otherwise clear: when, and where to. */
export default function TellMeForm({ rule, onDone }: TellMeFormProps) {
  const { t, i18n } = useTranslation(["views/messages", "common"]);
  const navigate = useNavigate();
  const { config, settings, status, changeRules } = useMessages();
  const text = useRuleText(config);
  const [changes, setChanges] = useState<Partial<MessageRule>>({});
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState("");

  const complete = {
    ...rule,
    channels: getUsualChannels(settings?.rules ?? [], status),
    ...changes,
  };
  const missing = findMissing(complete, placeKindOf(complete));
  const unready = complete.channels.filter(
    (channel) => status && !status.channels[channel].is_ready,
  );
  const timezone =
    settings && complete.start
      ? getNewTimezone(settings, status, config?.ui.timezone)
      : "";
  const { preview, isLoading } = useRulePreview(
    missing && missing !== "channel" ? null : complete,
    timezone,
  );

  const change = (more: Partial<MessageRule>) =>
    setChanges((changes) => ({ ...changes, ...more }));

  const save = async () => {
    setIsSaving(true);
    setError("");

    try {
      await changeRules(
        (rules) => [
          ...rules,
          {
            ...complete,
            name: makeUnique(
              text.suggestName(complete),
              rules.map(({ name }) => name),
            ),
          },
        ],
        timezone ? { timezone } : {},
      );
      onDone();
    } catch (error) {
      setError(getErrorMessage(error));
      setIsSaving(false);
    }
  };

  return (
    <div className="flex min-h-0 flex-col text-sm">
      <div className="scrollbar-container -mx-1 flex min-h-0 flex-col gap-5 overflow-y-auto px-1 pb-1">
        <div className="flex flex-col gap-1">
          <p className="font-medium">{text.suggestName(complete)}</p>
          <p
            className="min-h-5 text-pretty tabular-nums text-muted-foreground"
            role="status"
          >
            {preview &&
              !isLoading &&
              t("tellMe.preview", {
                count: preview.count,
                number: preview.count.toLocaleString(i18n.language),
              })}
          </p>
          {preview && !isLoading && preview.count > TOO_MANY && (
            <Hint isWarning>{t("preview.manyThere")}</Hint>
          )}
          <RecognitionHint rule={complete} />
          {complete.sounds.length > 0 && config && (
            <SoundHint
              rule={complete}
              config={config}
              cameras={Object.values(config.cameras)}
            />
          )}
        </div>
        <Part title={t("editor.when")}>
          <RuleHours
            hours={complete}
            onChange={change}
            isNeeded={false}
            text={text}
          />
        </Part>
        <Part title={t("editor.channels")}>
          <ChannelChips
            label={t("editor.channels")}
            chosen={complete.channels}
            onChange={(channels) => change({ channels })}
            text={text}
          />
          {unready.map((channel) => (
            <Hint key={channel} isWarning>
              {text.issueText({ kind: "not_ready", channel })}
            </Hint>
          ))}
          <BlockedHint
            channels={complete.channels.filter(
              (channel) => status?.channels[channel].is_blocked,
            )}
            text={text}
          />
        </Part>
      </div>
      {error && (
        <div className="pt-4" role="alert">
          <Hint isWarning>{t("saveFailed", { error })}</Hint>
        </div>
      )}
      <div className="flex items-center justify-between gap-2 pt-4 max-md:pb-3">
        <Button
          type="button"
          className="-ml-3"
          variant="ghost"
          size="sm"
          onClick={() => {
            handOver(complete);
            navigate("/settings?page=messages");
          }}
        >
          {t("tellMe.more")}
        </Button>
        <Button
          type="button"
          variant="select"
          size="sm"
          disabled={isSaving || missing !== null || !settings}
          onClick={save}
        >
          {isSaving
            ? t("button.saving", { ns: "common" })
            : t("button.save", { ns: "common" })}
        </Button>
      </div>
    </div>
  );
}

function Part({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-3">
      <h3 className="font-medium">{title}</h3>
      {children}
    </div>
  );
}
