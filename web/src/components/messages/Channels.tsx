import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { FaTriangleExclamation } from "react-icons/fa6";
import { LuBan } from "react-icons/lu";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import type { Messages } from "@/hooks/use-messages";
import type { RuleText } from "@/hooks/use-rule-text";
import { useTimeText } from "@/hooks/use-time-text";
import { type Channel, CHANNELS } from "@/types/messages";
import { getErrorMessage } from "@/utils/errorUtil";
import ChannelIcon from "./ChannelIcon";
import ChannelSetup from "./ChannelSetup";
import { ADDRESS_ID, getOwnAddress } from "./address";
import PushSetup from "./PushSetup";

type ChannelsProps = {
  messages: Messages;
  text: RuleText;
};

/** The ways that messages can go, and how to set them up. */
export default function Channels({ messages, text }: ChannelsProps) {
  const [open, setOpen] = useState<Channel | null>(null);
  const { settings, status } = messages;
  const hasMessenger = CHANNELS.some(
    // a notification opens the page that has asked for it
    (channel) => channel !== "push" && status?.channels[channel].is_ready,
  );

  return (
    <div className="flex flex-col gap-4">
      <ul className="divide-y divide-border">
        {CHANNELS.map((channel) => (
          <ChannelRow
            key={channel}
            channel={channel}
            messages={messages}
            text={text}
            isOpen={channel === open}
            onOpen={() => setOpen(channel)}
            onClose={() => setOpen(null)}
          />
        ))}
      </ul>
      {hasMessenger && !settings?.address && <LinkHint messages={messages} />}
    </div>
  );
}

type ChannelRowProps = ChannelsProps & {
  channel: Channel;
  isOpen: boolean;
  onOpen: () => void;
  onClose: () => void;
};

function ChannelRow({
  channel,
  messages,
  text,
  isOpen,
  onOpen,
  onClose,
}: ChannelRowProps) {
  const { t } = useTranslation(["views/messages", "common"]);
  const row = useRef<HTMLLIElement | null>(null);
  const button = useRef<HTMLButtonElement | null>(null);
  const isReady = messages.status?.channels[channel].is_ready;
  const name = text.channelText(channel);

  useEffect(() => {
    if (isOpen) {
      row.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
  }, [isOpen]);

  const close = () => {
    onClose();
    // what had the focus is gone then
    button.current?.focus();
  };

  return (
    <li
      ref={row}
      className="scroll-mt-4 py-3 first:pt-0 last:pb-0 max-md:scroll-mt-20"
    >
      <div className="flex items-start gap-3">
        <ChannelIcon
          channel={channel}
          className="mt-0.5 size-5 shrink-0 text-primary-variant"
        />
        <div className="flex min-w-0 flex-1 flex-col gap-0.5 text-sm">
          <span className="font-medium text-primary">{name}</span>
          <ChannelState channel={channel} messages={messages} />
        </div>
        <Button
          ref={button}
          type="button"
          className="shrink-0"
          variant="outline"
          size="sm"
          aria-expanded={isOpen}
          aria-label={
            isOpen
              ? undefined
              : isReady
                ? t("channels.changeOne", { channel: name })
                : t("channels.setUpOne", { channel: name })
          }
          onClick={isOpen ? onClose : onOpen}
        >
          {isOpen
            ? t("button.close", { ns: "common" })
            : isReady
              ? t("channels.change")
              : t("channels.setUp")}
        </Button>
      </div>
      <ChannelProblem channel={channel} messages={messages} text={text} />
      {isOpen && (
        <div className="pb-1 pt-4 sm:pl-8">
          {channel === "push" ? (
            <PushSetup messages={messages} text={text} />
          ) : (
            <ChannelSetup
              channel={channel}
              messages={messages}
              text={text}
              onDone={close}
              onCancel={close}
            />
          )}
        </div>
      )}
    </li>
  );
}

/** Without its own address, Frigate can't link to what a message is about. */
function LinkHint({ messages: { save } }: Pick<ChannelsProps, "messages">) {
  const { t } = useTranslation(["views/messages"]);
  const [isBusy, setIsBusy] = useState(false);
  const address = getOwnAddress();

  const use = (address: string) => {
    setIsBusy(true);
    save({ address }).catch((error) => {
      toast.error(t("saveFailed", { error: getErrorMessage(error) }));
      setIsBusy(false);
    });
  };

  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-border pt-4 text-sm">
      <p className="min-w-48 flex-1 text-pretty text-muted-foreground">
        {t("channels.noLink")}
      </p>
      {address ? (
        <Button
          type="button"
          className="h-auto min-h-9 whitespace-normal [overflow-wrap:anywhere]"
          variant="outline"
          size="sm"
          disabled={isBusy}
          onClick={() => use(address)}
        >
          {t("channels.useAddress", { address })}
        </Button>
      ) : (
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => document.getElementById(ADDRESS_ID)?.focus()}
        >
          {t("channels.enterAddress")}
        </Button>
      )}
    </div>
  );
}

type ChannelProblemProps = ChannelsProps & { channel: Channel };
type ChannelStateProps = Omit<ChannelProblemProps, "text">;

/** Whether messages get through there. */
function ChannelState({
  channel,
  messages: { status, settings },
}: ChannelStateProps) {
  const { t } = useTranslation(["views/messages"]);
  const timeText = useTimeText();

  if (!status) {
    return null;
  }

  const { is_ready, waiting, last_sent } = status.channels[channel];
  const chat = settings?.channels.telegram.chat_id;

  if (!is_ready) {
    return (
      <p className="text-pretty text-muted-foreground">
        {t(`channel.${channel}.desc`)}
      </p>
    );
  }

  return (
    <p className="text-pretty text-muted-foreground">
      {[
        channel === "push"
          ? t("channels.devices", { count: status.devices })
          : channel === "telegram" && chat
            ? t("channels.chat", { chat })
            : t("channels.ready"),
        last_sent &&
          t("channels.lastSent", { time: timeText(last_sent, "moment") }),
        waiting > 0 && t("channels.waiting", { count: waiting }),
      ]
        .filter(Boolean)
        .join(" · ")}
    </p>
  );
}

/** Why messages don't get through at the moment. */
function ChannelProblem({ channel, messages, text }: ChannelProblemProps) {
  const { t } = useTranslation(["views/messages"]);
  const timeText = useTimeText();
  const { is_ready, is_blocked, problem } =
    messages.status?.channels[channel] ?? {};

  if (is_blocked) {
    return (
      <p className="mt-1 flex items-start gap-1.5 text-sm sm:pl-8">
        <LuBan
          aria-hidden
          className="mt-0.5 size-3.5 shrink-0 text-amber-600 dark:text-amber-400"
        />
        <span className="text-pretty text-muted-foreground">
          {text.troubleText(channel, "offline")}{" "}
          <Link
            className="whitespace-nowrap text-primary underline underline-offset-2"
            to="/settings?page=localMode"
          >
            {t("channels.openLocalMode")}
          </Link>
        </span>
      </p>
    );
  }

  if (!is_ready || !problem) {
    return null;
  }

  return (
    <p className="mt-1 flex items-start gap-1.5 text-sm sm:pl-8">
      <FaTriangleExclamation
        aria-hidden
        className="mt-0.5 size-3.5 shrink-0 text-yellow-500"
      />
      <span className="text-pretty [overflow-wrap:anywhere]">
        {text.troubleText(channel, problem.trouble)}{" "}
        {problem.detail && `(${problem.detail}) `}
        <span className="text-muted-foreground">
          {t("channels.since", { time: timeText(problem.since, "moment") })}
        </span>
      </span>
    </p>
  );
}
