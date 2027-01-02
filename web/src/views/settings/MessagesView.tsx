import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import BlockedHint from "@/components/messages/BlockedHint";
import ChannelChips from "@/components/messages/ChannelChips";
import Channels from "@/components/messages/Channels";
import MoreSettings from "@/components/messages/MoreSettings";
import { PauseButton, Paused } from "@/components/messages/PauseMessages";
import RuleEditor, { type Draft } from "@/components/messages/RuleEditor";
import RuleList from "@/components/messages/RuleList";
import { AddRule, TemplateButtons } from "@/components/messages/RuleTemplates";
import SentMessages from "@/components/messages/SentMessages";
import SettingsPage, {
  SettingsGroup,
} from "@/components/settings/SettingsPage";
import SettingsRow from "@/components/settings/SettingsRow";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { useTimezone } from "@/hooks/use-date-utils";
import { useDocDomain } from "@/hooks/use-doc-domain";
import { type MessagesChanges, useMessages } from "@/hooks/use-messages";
import { type RuleText, useRuleText } from "@/hooks/use-rule-text";
import { forgetHandedOver, getHandedOver } from "@/lib/messages/handover";
import {
  getTemplates,
  getUsualChannels,
  makeRule,
  placeKindOf,
  ruleKindOf,
  type Template,
} from "@/lib/messages/rules";
import { getNewTimezone } from "@/lib/messages/timezone";
import type {
  MessageRule,
  MessagesConfig,
  MessagesStatus,
} from "@/types/messages";
import { isReplayCamera } from "@/utils/cameraUtil";
import { getErrorMessage } from "@/utils/errorUtil";

/** Tells people through a messenger or on their phones when something happens. */
export default function MessagesView() {
  const { t } = useTranslation(["views/messages", "common"]);
  const { getLocaleDocUrl } = useDocDomain();
  const messages = useMessages();
  const { config, settings, status, error, pause } = messages;
  const text = useRuleText(config);
  const timezone = useTimezone(config);
  // another page may have prepared a rule
  const [draft, setDraft] = useState<Draft | null>(() => {
    const rule = getHandedOver();
    return (
      rule && {
        rule,
        kind: ruleKindOf(rule),
        place: placeKindOf(rule),
        original: null,
      }
    );
  });
  // the rule that was open, to go back to it in the list
  const last = useRef<string | null>(null);
  const page = useRef<HTMLDivElement | null>(null);

  useEffect(forgetHandedOver, []);

  useEffect(() => {
    document.title = t("documentTitle");
  }, [t]);

  useEffect(() => {
    if (!draft && last.current !== null) {
      const { current: name } = last;
      const buttons = page.current?.querySelectorAll<HTMLElement>(
        "[data-rule], [data-add-rule]",
      );
      const button = [...(buttons ?? [])].find(
        ({ dataset }) => (dataset.rule ?? "") === name,
      );
      button?.focus();
      last.current = null;
    }
  }, [draft]);

  const cameras = useMemo(
    () =>
      Object.values(config?.cameras ?? {})
        .filter(({ name }) => !isReplayCamera(name))
        .sort((a, b) => a.ui.order - b.ui.order),
    [config],
  );
  const arePeopleRecognized = !!config?.people?.enabled;
  const templates = useMemo(
    () => getTemplates(cameras, arePeopleRecognized),
    [cameras, arePeopleRecognized],
  );

  /** Do something, and tell if it doesn't work. */
  const attempt = useCallback(
    async (action: Promise<unknown>) => {
      try {
        await action;
        return true;
      } catch (error) {
        toast.error(t("saveFailed", { error: getErrorMessage(error) }), {
          position: "top-center",
        });
        return false;
      }
    },
    [t],
  );
  const change = (changes: MessagesChanges) => attempt(messages.save(changes));
  const changeRules = (
    ...args: Parameters<typeof messages.changeRules>
  ): Promise<boolean> => attempt(messages.changeRules(...args));

  if (!config || !settings) {
    return <ActivityIndicator />;
  }

  const { rules, problems } = settings;
  const newTimezone = getNewTimezone(settings, status, config.ui.timezone);

  const open = (rule: MessageRule, place = placeKindOf(rule)) =>
    setDraft({
      rule,
      kind: ruleKindOf(rule),
      place,
      original: rule.name || null,
    });

  const add = (template: Template | null) => {
    const channels = getUsualChannels(rules, status);
    open(makeRule({ ...template?.changes, channels }), template?.place);
  };

  const undoToast = (message: string, onUndo: () => void) => {
    const id = toast(message, {
      position: "top-center",
      duration: 10_000,
      action: (
        <Button
          className="ml-auto shrink-0"
          size="sm"
          onClick={() => {
            toast.dismiss(id);
            onUndo();
          }}
        >
          {t("button.undo", { ns: "common" })}
        </Button>
      ),
    });
  };

  const store = async (rule: MessageRule, original: string | null) => {
    const hasTime = Boolean(rule.start);
    const isDone = await changeRules(
      (rules) =>
        rules.some(({ name }) => name === original)
          ? rules.map((other) => (other.name === original ? rule : other))
          : [...rules, rule],
      hasTime && newTimezone ? { timezone: newTimezone } : {},
    );

    if (isDone) {
      last.current = rule.name;
      setDraft(null);
    }
  };

  const remove = async (name: string) => {
    const index = rules.findIndex((rule) => rule.name === name);
    const rule = rules[index];

    if (
      await changeRules((rules) => rules.filter((one) => one.name !== name))
    ) {
      last.current = "";
      setDraft(null);
      undoToast(t("editor.deleted", { name }), () =>
        changeRules((rules) => [
          ...rules.slice(0, index),
          rule,
          ...rules.slice(index),
        ]),
      );
    }
  };

  if (draft) {
    const { original } = draft;

    return (
      <div className="px-2 pt-2">
        <RuleEditor
          draft={draft}
          config={config}
          cameras={cameras}
          others={rules
            .map(({ name }) => name)
            .filter((name) => name !== original)}
          messages={messages}
          text={text}
          timezone={newTimezone}
          onSave={(rule) => store(rule, original)}
          onClose={(lost) => {
            last.current = original ?? "";
            setDraft(null);

            if (lost) {
              undoToast(t("editor.dropped"), () => setDraft(lost));
            }
          }}
          onDelete={() => original !== null && remove(original)}
        />
      </div>
    );
  }

  return (
    <SettingsPage
      title={t("title")}
      description={t("description")}
      docsUrl={getLocaleDocUrl("configuration/messages")}
      actions={
        rules.length > 0 &&
        status &&
        !status.is_paused && <PauseButton timezone={timezone} pause={pause} />
      }
    >
      <div ref={page} className="contents">
        {status?.is_paused && (
          <Paused
            status={status}
            hasProblems={problems.enabled}
            pause={pause}
          />
        )}
        {error && !status && (
          <p className="text-sm text-danger">
            {t("loadFailed", { error: getErrorMessage(error) })}
          </p>
        )}
        <SettingsGroup
          title={t("rules.title")}
          description={rules.length > 0 ? undefined : t("rules.empty")}
          className="flex flex-col gap-4"
        >
          {rules.length > 0 ? (
            <>
              <RuleList
                rules={rules}
                cameras={cameras}
                status={status}
                text={text}
                onOpen={(rule) => open(rule)}
                onEnabled={async ({ name }, enabled) => {
                  await changeRules((rules) =>
                    rules.map((rule) =>
                      rule.name === name ? { ...rule, enabled } : rule,
                    ),
                  );
                }}
              />
              <AddRule templates={templates} onChoose={add} />
            </>
          ) : (
            <TemplateButtons templates={templates} text={text} onChoose={add} />
          )}
        </SettingsGroup>
        <SettingsGroup
          title={t("channels.title")}
          description={t("channels.desc")}
        >
          <Channels messages={messages} text={text} />
        </SettingsGroup>
        <Problems
          problems={problems}
          status={status}
          text={text}
          onSave={change}
        />
        {status && (
          <SettingsGroup title={t("sent.title")}>
            <SentMessages sent={status.messages} text={text} />
          </SettingsGroup>
        )}
        <SettingsGroup title={t("more.title")}>
          <MoreSettings settings={settings} status={status} onSave={change} />
        </SettingsGroup>
      </div>
    </SettingsPage>
  );
}

type ProblemsProps = {
  problems: MessagesConfig["problems"];
  status: MessagesStatus | undefined;
  text: RuleText;
  onSave: (changes: MessagesChanges) => Promise<unknown>;
};

/** Messages about Frigate itself, like a camera that's offline. */
function Problems({ problems, status, text, onSave }: ProblemsProps) {
  const { t } = useTranslation(["views/messages"]);
  const [isBusy, setIsBusy] = useState(false);
  const { enabled, channels } = problems;

  const save = (changes: Partial<MessagesConfig["problems"]>) => {
    setIsBusy(true);
    onSave({ problems: { ...problems, ...changes } }).finally(() =>
      setIsBusy(false),
    );
  };

  return (
    <SettingsGroup title={t("problems.title")} className="flex flex-col gap-4">
      <SettingsRow
        id="message-problems"
        label={t("problems.label")}
        desc={t("problems.desc")}
      >
        <Switch
          id="message-problems"
          checked={enabled}
          disabled={isBusy}
          onCheckedChange={(enabled) => save({ enabled })}
        />
      </SettingsRow>
      {enabled && (
        <div className="flex flex-col gap-3">
          <ChannelChips
            label={t("editor.channels")}
            chosen={channels}
            onChange={(channels) => save({ channels })}
            text={text}
            disabled={isBusy}
          />
          <BlockedHint
            channels={channels.filter(
              (channel) => status?.channels[channel].is_blocked,
            )}
            text={text}
          />
        </div>
      )}
    </SettingsGroup>
  );
}
