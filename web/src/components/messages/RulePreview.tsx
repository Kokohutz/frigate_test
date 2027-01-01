import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { baseUrl } from "@/api/baseUrl";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import type { RuleText } from "@/hooks/use-rule-text";
import { useTimeText } from "@/hooks/use-time-text";
import { placeKindOf, ruleKindOf, TOO_MANY } from "@/lib/messages/rules";
import { cn } from "@/lib/utils";
import {
  type MessageRule,
  type PreviewMessage,
  type RulePreview as Preview,
  WEEKDAYS,
} from "@/types/messages";
import { getIconForLabel } from "@/utils/iconUtil";
import Hint from "./Hint";
import RuleIcon from "./RuleIcon";

const DAY = 24 * 3600;

/** How many examples are shown at first. */
const FEW = 4;

type RulePreviewProps = {
  rule: MessageRule;
  preview: Preview | null;
  isLoading: boolean;
  hasFailed: boolean;
  text: RuleText;
};

/** What a rule would have told in the last days, to see whether it's the right one. */
export default function RulePreview({
  rule,
  preview,
  isLoading,
  hasFailed,
  text,
}: RulePreviewProps) {
  const { t, i18n } = useTranslation(["views/messages"]);

  if (hasFailed) {
    return <Hint isWarning>{t("preview.failed")}</Hint>;
  }

  if (!preview) {
    return isLoading ? (
      <div className="flex flex-col gap-4">
        <Skeleton className="h-10 w-40" />
        <Skeleton className="h-20 w-full" />
        <Skeleton className="h-12 w-full" />
      </div>
    ) : (
      <p className="text-pretty text-sm text-muted-foreground">
        {t("preview.incomplete")}
      </p>
    );
  }

  const { count, days, messages } = preview;
  const found = days.reduce((sum, day) => sum + day.found, 0);

  return (
    <div
      className={cn(
        "flex flex-col gap-5 transition-opacity",
        isLoading && "opacity-50",
      )}
      aria-busy={isLoading}
    >
      <div role="status">
        <p className="flex items-baseline gap-2">
          <span className="text-3xl font-semibold tabular-nums">
            {count.toLocaleString(i18n.language)}
          </span>
          <span className="text-sm text-muted-foreground">
            {t("preview.messages", { count })}
          </span>
        </p>
        <p className="mt-1 text-pretty text-sm text-muted-foreground">
          {t("preview.lastDays")}
          {!rule.nobody &&
            found > count &&
            ` ${t("preview.found", {
              count: found,
              number: found.toLocaleString(i18n.language),
            })}`}
        </p>
      </div>
      <Days days={days} text={text} />
      <Hints rule={rule} preview={preview} />
      {messages.length > 0 && <Examples rule={rule} messages={messages} />}
    </div>
  );
}

type DaysProps = {
  days: Preview["days"];
  text: RuleText;
};

/** How many messages there would have been on each day. */
function Days({ days, text }: DaysProps) {
  const { t, i18n } = useTranslation(["views/messages"]);
  const most = Math.max(1, ...days.map(({ messages }) => messages));

  return (
    <ul
      className="flex h-24 items-stretch gap-1"
      aria-label={t("preview.days")}
    >
      {days.map(({ date, messages }) => {
        // midnight there is during the day before or after in many places
        const weekday =
          WEEKDAYS[(new Date(`${date}T12:00:00Z`).getUTCDay() + 6) % 7];

        return (
          <li key={date} className="flex min-w-0 flex-1 flex-col items-center">
            <div className="flex w-full flex-1 flex-col items-center justify-end">
              <span
                className={cn(
                  "text-xs tabular-nums",
                  messages > 0 ? "text-primary" : "text-muted-foreground",
                )}
              >
                {messages.toLocaleString(i18n.language)}
              </span>
              <div
                className="mt-1 w-full max-w-6 rounded-t bg-selected transition-[height] duration-200"
                style={{
                  height:
                    messages > 0 ? `max(2px, ${(messages / most) * 70}%)` : 0,
                }}
              />
            </div>
            <span className="w-full truncate border-t border-border pt-1 text-center text-xs text-muted-foreground">
              {text.dayText(weekday, "short")}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

/** What to know about these numbers. */
function Hints({ rule, preview }: { rule: MessageRule; preview: Preview }) {
  const { t } = useTranslation(["views/messages"]);
  const timeText = useTimeText();
  const { count, since, known_since, days } = preview;
  const start = Date.now() / 1000 - (days.length - 1) * DAY;
  const isHeard = ruleKindOf(rule) === "sounds";

  if (known_since === null) {
    return (
      <Hint>
        {t(isHeard ? "preview.nothingHeard" : "preview.nothingSaved")}
      </Hint>
    );
  }

  return (
    <>
      {count > TOO_MANY && (
        <Hint isWarning>
          {placeKindOf(rule) === "anywhere" && !isHeard
            ? t("preview.many")
            : t("preview.manyThere")}
        </Hint>
      )}
      {Math.max(since, known_since) > start && (
        <Hint>
          {since > known_since
            ? t("preview.onlySince", {
                time: `${timeText(since, "date")}, ${timeText(since, "minute")}`,
              })
            : t(isHeard ? "preview.heardSince" : "preview.savedSince", {
                date: timeText(known_since, "date"),
              })}
        </Hint>
      )}
    </>
  );
}

type ExamplesProps = {
  rule: MessageRule;
  messages: PreviewMessage[];
};

/** The last messages that there would have been. */
function Examples({ rule, messages }: ExamplesProps) {
  const { t } = useTranslation(["views/messages"]);
  const timeText = useTimeText();
  const [isAll, setIsAll] = useState(false);

  return (
    <div className="flex flex-col gap-3">
      <h3 className="text-sm font-medium">{t("preview.examples")}</h3>
      <ul className="flex flex-col gap-3">
        {messages.slice(0, isAll ? undefined : FEW).map((message) => (
          <li
            key={message.id ?? message.time}
            className="flex items-center gap-3 text-sm"
          >
            {message.id ? (
              <Picture
                id={message.id}
                icon={getIconForLabel(
                  message.label ?? "",
                  ruleKindOf(rule) === "sounds" ? "audio" : "object",
                  "size-5 text-muted-foreground",
                )}
              />
            ) : (
              <span className="flex size-10 shrink-0 items-center justify-center rounded-md bg-background dark:bg-background_alt">
                <RuleIcon
                  rule={rule}
                  className="size-5 text-muted-foreground"
                />
              </span>
            )}
            <div className="min-w-0">
              <p className="whitespace-pre-line">
                {message.text ??
                  t("preview.nobody", {
                    start: timeText(message.start ?? message.time, "minute"),
                    end: timeText(message.time, "minute"),
                  })}
              </p>
              <p className="text-xs text-muted-foreground">
                {timeText(message.time, "day")}
              </p>
            </div>
          </li>
        ))}
      </ul>
      {messages.length > FEW && !isAll && (
        <Button
          type="button"
          className="h-auto self-start p-0"
          variant="link"
          size="sm"
          onClick={() => setIsAll(true)}
        >
          {t("preview.more")}
        </Button>
      )}
    </div>
  );
}

/** @param icon For when its picture is gone */
function Picture({ id, icon }: { id: string; icon: ReactNode }) {
  const { t } = useTranslation(["views/messages"]);
  const [isGone, setIsGone] = useState(false);

  return (
    <Link
      className="shrink-0 rounded-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      to={`/explore?event_id=${id}`}
      target="_blank"
      aria-label={t("preview.open")}
    >
      {isGone ? (
        <span className="flex size-10 items-center justify-center rounded-md bg-background dark:bg-background_alt">
          {icon}
        </span>
      ) : (
        <img
          className="size-10 rounded-md bg-background object-cover"
          src={`${baseUrl}api/events/${id}/thumbnail.webp`}
          alt=""
          loading="lazy"
          onError={() => setIsGone(true)}
        />
      )}
    </Link>
  );
}
