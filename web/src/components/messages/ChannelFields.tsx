import { type ReactNode, useId, useState } from "react";
import { Trans, useTranslation } from "react-i18next";
import { LuDices, LuExternalLink, LuSearch } from "react-icons/lu";
import CopyableCode from "@/components/CopyableCode";
import { CheckResult } from "@/components/config-form/theme/widgets/CheckResult";
import SecretInput from "@/components/input/SecretInput";
import ToggleChips from "@/components/input/ToggleChips";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { findChats } from "@/hooks/use-messages";
import type { RuleText } from "@/hooks/use-rule-text";
import { REDACTED_CREDENTIAL_SENTINEL } from "@/lib/const";
import {
  type ChannelValues,
  makeTopic,
  PUBLIC_NTFY,
} from "@/lib/messages/channels";
import type { ChatsAnswer, MessengerChannel } from "@/types/messages";
import { getErrorMessage } from "@/utils/errorUtil";

type FieldsProps = {
  values: ChannelValues;
  onChange: (changes: ChannelValues) => void;
  text: RuleText;
};

/** What Frigate has to know about a messenger, and where to get it. */
export default function ChannelFields({
  channel,
  ...props
}: FieldsProps & { channel: MessengerChannel }) {
  switch (channel) {
    case "telegram":
      return <TelegramFields {...props} />;
    case "discord":
      return <DiscordFields {...props} />;
    case "slack":
      return <SlackFields {...props} />;
    case "ntfy":
      return <NtfyFields {...props} />;
    case "webhook":
      return <WebhookFields {...props} />;
  }
}

function TelegramFields({ values, onChange, text }: FieldsProps) {
  const { t } = useTranslation(["views/messages"]);
  const id = useId();
  const { bot_token = "", chat_id = "" } = values;

  return (
    <Steps>
      <li>
        <p className="text-pretty">
          <Trans
            ns="views/messages"
            components={{
              code: <code className="font-mono text-primary" />,
              botfather: <ExternalLink href="https://t.me/BotFather" />,
            }}
          >
            telegram.makeBot
          </Trans>
        </p>
        <Field id={`${id}-token`} label={t("telegram.token")}>
          <SecretInput
            id={`${id}-token`}
            label={t("telegram.token")}
            value={bot_token}
            placeholder="123456789:AAE…"
            onChange={(bot_token) => onChange({ bot_token })}
          />
        </Field>
      </li>
      <li>
        <p className="text-pretty">{t("telegram.write")}</p>
        <Chats
          token={bot_token}
          chosen={chat_id}
          onChoose={(chat_id) => onChange({ chat_id })}
          text={text}
        />
      </li>
    </Steps>
  );
}

type ChatsProps = {
  token: string;
  chosen: string;
  onChoose: (id: string) => void;
  text: RuleText;
};

/** Finds the number of a chat, which Telegram shows to nobody. */
function Chats({ token, chosen, onChoose, text }: ChatsProps) {
  const { t } = useTranslation(["views/messages"]);
  const id = useId();
  const [isBusy, setIsBusy] = useState(false);
  const [answer, setAnswer] = useState<ChatsAnswer | null>(null);
  const [error, setError] = useState<string | null>(null);

  const look = async () => {
    setIsBusy(true);
    setAnswer(null);
    setError(null);

    try {
      const answer = await findChats(token.trim());
      setAnswer(answer);

      // most people have only one
      if (answer.success && answer.chats.length === 1) {
        onChoose(answer.chats[0].id);
      }
    } catch (error) {
      setError(getErrorMessage(error));
    } finally {
      setIsBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-3">
      <Field id={id} label={t("telegram.chat")}>
        <div className="flex gap-2">
          <Input
            id={id}
            inputMode="numeric"
            autoComplete="off"
            value={chosen}
            onChange={(event) => onChoose(event.target.value)}
          />
          <Button
            type="button"
            className="h-10 shrink-0 gap-2"
            variant="outline"
            size="sm"
            disabled={isBusy || !token.trim()}
            onClick={look}
          >
            <LuSearch aria-hidden className="size-4" />
            {isBusy ? t("telegram.finding") : t("telegram.find")}
          </Button>
        </div>
      </Field>
      <div role="status" className="empty:hidden">
        {error && <CheckResult isGood={false}>{error}</CheckResult>}
        {answer && !answer.success && (
          <CheckResult isGood={false} details={answer.detail}>
            {text.troubleText("telegram", answer.trouble)}
          </CheckResult>
        )}
        {answer?.success && answer.chats.length === 0 && (
          <CheckResult isGood={false}>
            <Trans
              ns="views/messages"
              values={{ bot: answer.bot }}
              components={{
                bot: <ExternalLink href={`https://t.me/${answer.bot}`} />,
              }}
            >
              telegram.nobody
            </Trans>
          </CheckResult>
        )}
      </div>
      {answer?.success && answer.chats.length > 0 && (
        <ToggleChips
          label={t("telegram.found")}
          options={answer.chats.map(({ id, name }) => ({
            value: id,
            text: name,
          }))}
          chosen={[chosen]}
          onChange={([id]) => onChoose(id)}
          isSingle
        />
      )}
    </div>
  );
}

function DiscordFields({ values, onChange }: FieldsProps) {
  const { t } = useTranslation(["views/messages"]);

  return (
    <AddressField
      hint={t("discord.make")}
      label={t("discord.address")}
      placeholder="https://discord.com/api/webhooks/…"
      value={values.webhook_url ?? ""}
      onChange={(webhook_url) => onChange({ webhook_url })}
    />
  );
}

function SlackFields({ values, onChange }: FieldsProps) {
  const { t } = useTranslation(["views/messages"]);

  return (
    <AddressField
      hint={
        <Trans
          ns="views/messages"
          components={{
            apps: <ExternalLink href="https://api.slack.com/apps" />,
          }}
        >
          slack.make
        </Trans>
      }
      label={t("slack.address")}
      placeholder="https://hooks.slack.com/services/…"
      value={values.webhook_url ?? ""}
      onChange={(webhook_url) => onChange({ webhook_url })}
    />
  );
}

function WebhookFields({ values, onChange }: FieldsProps) {
  const { t } = useTranslation(["views/messages"]);

  return (
    <AddressField
      hint={t("webhook.what")}
      label={t("webhook.address")}
      placeholder="http://192.168.1.10:8080/frigate"
      value={values.url ?? ""}
      onChange={(url) => onChange({ url })}
    />
  );
}

function NtfyFields({ values, onChange }: FieldsProps) {
  const { t } = useTranslation(["views/messages"]);
  const id = useId();
  const { url = "", topic = "", token = "" } = values;
  const hasTopic = topic && topic !== REDACTED_CREDENTIAL_SENTINEL;

  return (
    <Steps>
      <li>
        <p className="text-pretty">{t("ntfy.chooseTopic")}</p>
        <Field id={`${id}-topic`} label={t("ntfy.topic")}>
          <div className="flex gap-2">
            <SecretInput
              id={`${id}-topic`}
              className="flex-1"
              label={t("ntfy.topic")}
              value={topic}
              onChange={(topic) => onChange({ topic })}
            />
            <Button
              type="button"
              className="h-10 shrink-0 gap-2"
              variant="outline"
              size="sm"
              onClick={() => onChange({ topic: makeTopic() })}
            >
              <LuDices aria-hidden className="size-4" />
              {t("ntfy.makeUp")}
            </Button>
          </div>
        </Field>
      </li>
      <li>
        <p className="text-pretty">{t("ntfy.subscribe")}</p>
        {hasTopic && (
          <CopyableCode
            className="mt-2 [&_pre]:bg-background dark:[&_pre]:bg-background_alt"
            code={topic.trim()}
            label={t("ntfy.topic")}
          />
        )}
      </li>
      <li>
        <p className="text-pretty">{t("ntfy.own")}</p>
        <div className="grid gap-x-4 sm:grid-cols-2">
          <Field id={`${id}-url`} label={t("ntfy.server")}>
            <Input
              id={`${id}-url`}
              type="url"
              value={url}
              placeholder={PUBLIC_NTFY}
              onChange={(event) => onChange({ url: event.target.value })}
            />
          </Field>
          <Field id={`${id}-token`} label={t("ntfy.token")}>
            <SecretInput
              id={`${id}-token`}
              label={t("ntfy.token")}
              value={token}
              placeholder={t("ntfy.optional")}
              onChange={(token) => onChange({ token })}
            />
          </Field>
        </div>
      </li>
    </Steps>
  );
}

type AddressFieldProps = {
  hint: ReactNode;
  label: string;
  placeholder: string;
  value: string;
  onChange: (value: string) => void;
};

/** An address that nobody else should know, as everybody who does can write there. */
function AddressField({ hint, label, ...props }: AddressFieldProps) {
  const id = useId();

  return (
    <div className="text-sm">
      <p className="text-pretty">{hint}</p>
      <Field id={id} label={label}>
        <SecretInput id={id} label={label} {...props} />
      </Field>
    </div>
  );
}

function Steps({ children }: { children: ReactNode }) {
  return (
    <ol className="flex list-decimal flex-col gap-5 pl-5 text-sm marker:text-muted-foreground">
      {children}
    </ol>
  );
}

type FieldProps = {
  id: string;
  label: string;
  children: ReactNode;
};

function Field({ id, label, children }: FieldProps) {
  return (
    <div className="mt-3 flex flex-col gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      {children}
    </div>
  );
}

type ExternalLinkProps = {
  href: string;
  /** Comes from the text. */
  children?: ReactNode;
};

function ExternalLink({ href, children }: ExternalLinkProps) {
  return (
    <a
      className="whitespace-nowrap text-primary underline underline-offset-2"
      href={href}
      target="_blank"
      rel="noopener noreferrer"
    >
      {children}
      <LuExternalLink aria-hidden className="ml-1 inline-flex size-3" />
    </a>
  );
}
