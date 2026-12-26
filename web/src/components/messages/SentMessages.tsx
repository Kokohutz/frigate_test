import { useState } from "react";
import { useTranslation } from "react-i18next";
import { FaTriangleExclamation } from "react-icons/fa6";
import {
  LuBellOff,
  LuCheck,
  LuClock,
  LuMessageSquareText,
} from "react-icons/lu";
import { Link } from "react-router-dom";
import { baseUrl } from "@/api/baseUrl";
import { Button } from "@/components/ui/button";
import type { RuleText } from "@/hooks/use-rule-text";
import { useTimeText } from "@/hooks/use-time-text";
import { cn } from "@/lib/utils";
import type { Delivery, SentMessage } from "@/types/messages";
import ChannelIcon from "./ChannelIcon";

/** How many are shown at first. */
const FEW = 5;

type SentMessagesProps = {
  /** The newest one first. */
  sent: SentMessage[];
  text: RuleText;
};

/** What was sent lately, and whether it has arrived. */
export default function SentMessages({ sent, text }: SentMessagesProps) {
  const { t } = useTranslation(["views/messages"]);
  const [isAll, setIsAll] = useState(false);

  if (sent.length === 0) {
    return <p className="text-sm text-muted-foreground">{t("sent.nothing")}</p>;
  }

  return (
    <div className="flex flex-col gap-3">
      <ul className="divide-y divide-border">
        {sent.slice(0, isAll ? undefined : FEW).map((message) => (
          <Item key={message.id} message={message} text={text} />
        ))}
      </ul>
      {sent.length > FEW && !isAll && (
        <Button
          type="button"
          className="h-auto self-start p-0"
          variant="link"
          size="sm"
          onClick={() => setIsAll(true)}
        >
          {t("sent.all", { number: sent.length })}
        </Button>
      )}
    </div>
  );
}

type ItemProps = {
  message: SentMessage;
  text: RuleText;
};

function Item({
  message: { title, text: words, time, picture, page, deliveries },
  text,
}: ItemProps) {
  const timeText = useTimeText();

  return (
    <li className="flex items-start gap-3 py-3 text-sm first:pt-0 last:pb-0">
      <MessagePicture path={picture} />
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <div className="flex flex-wrap items-baseline justify-between gap-x-3">
          {page ? (
            <Link
              className="rounded-sm font-medium [overflow-wrap:anywhere] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              to={page}
            >
              {title}
            </Link>
          ) : (
            <span className="font-medium [overflow-wrap:anywhere]">
              {title}
            </span>
          )}
          <span className="text-xs tabular-nums text-muted-foreground">
            {timeText(time, "day")}, {timeText(time, "minute")}
          </span>
        </div>
        <p className="whitespace-pre-line text-muted-foreground [overflow-wrap:anywhere]">
          {words}
        </p>
        <Deliveries deliveries={deliveries} text={text} />
      </div>
    </li>
  );
}

/** What a message shows, or a sign that it has no picture. */
export function MessagePicture({ path }: { path: string }) {
  const [isGone, setIsGone] = useState(false);

  return path && !isGone ? (
    <img
      className="h-12 w-16 shrink-0 rounded-md bg-background object-cover"
      src={`${baseUrl}${path.replace(/^\//, "")}`}
      alt=""
      loading="lazy"
      onError={() => setIsGone(true)}
    />
  ) : (
    <span className="flex h-12 w-16 shrink-0 items-center justify-center rounded-md bg-background dark:bg-background_alt">
      <LuMessageSquareText
        aria-hidden
        className="size-5 text-muted-foreground"
      />
    </span>
  );
}

type DeliveriesProps = {
  deliveries: Delivery[];
  text: RuleText;
};

/** Whether it has arrived everywhere, and if not, why. */
function Deliveries({ deliveries, text }: DeliveriesProps) {
  const { t } = useTranslation(["views/messages"]);
  const troubles = deliveries.filter(
    ({ state, trouble }) => state !== "sent" && trouble,
  );

  return (
    <>
      <ul className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs">
        {deliveries.map(({ channel, state }) => (
          <li key={channel} className="flex flex-wrap items-center gap-x-1.5">
            <ChannelIcon channel={channel} className="size-3.5 shrink-0" />
            {text.channelText(channel)}
            <span className="flex items-center gap-1.5">
              <DeliveryIcon state={state} />
              <span className={cn(state === "sent" && "sr-only")}>
                {t(`sent.${state}`)}
              </span>
            </span>
          </li>
        ))}
      </ul>
      {troubles.map(({ channel, trouble, detail }) => (
        <p
          key={channel}
          className="text-pretty text-xs text-muted-foreground [overflow-wrap:anywhere]"
        >
          {text.channelText(channel)}:{" "}
          {trouble && text.troubleText(channel, trouble)}
          {detail && ` (${detail})`}
        </p>
      ))}
    </>
  );
}

function DeliveryIcon({ state }: Pick<Delivery, "state">) {
  switch (state) {
    case "sent":
      return <LuCheck aria-hidden className="size-3.5 text-success" />;
    case "waiting":
      return <LuClock aria-hidden className="size-3.5 text-muted-foreground" />;
    case "suspended":
      return (
        <LuBellOff aria-hidden className="size-3.5 text-muted-foreground" />
      );
    case "failed":
      return (
        <FaTriangleExclamation
          aria-hidden
          className="size-3.5 text-yellow-500"
        />
      );
  }
}
