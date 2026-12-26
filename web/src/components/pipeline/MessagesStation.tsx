import { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { FaTriangleExclamation } from "react-icons/fa6";
import { LuMessageSquareText, LuPause } from "react-icons/lu";
import { SiMqtt } from "react-icons/si";
import { Link } from "react-router-dom";
import TimeAgo from "@/components/dynamic/TimeAgo";
import ChannelIcon from "@/components/messages/ChannelIcon";
import { MessagePicture } from "@/components/messages/SentMessages";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import type { Messages } from "@/hooks/use-messages";
import { useRuleText } from "@/hooks/use-rule-text";
import { useTimeText } from "@/hooks/use-time-text";
import { isMqttBlocked } from "@/lib/localMode";
import { cn } from "@/lib/utils";
import type { FrigateStats } from "@/types/stats";
import {
  type Channel,
  CHANNELS,
  type ChannelStatus,
  type SentMessage,
} from "@/types/messages";
import Station, { TextLink, Trouble } from "./Station";

const SETTINGS = "/settings?page=messages";
const MQTT_SETTINGS = "/settings?page=systemMqtt";
/** As many as fit into a column of their own. */
const LATEST = 8;
/** For everybody who has to scroll there. */
const FEW = 4;

type MessagesStationProps = {
  messages: Messages;
  stats?: FrigateStats;
};

/** How people and other systems hear about it. */
export default function MessagesStation({
  messages: { config, settings, status, error },
  stats,
}: MessagesStationProps) {
  const { t } = useTranslation(["views/pipeline"]);
  const isReady =
    !!status && CHANNELS.some((channel) => status.channels[channel].is_ready);
  const hasRules = !!settings?.rules.some(({ enabled }) => enabled);

  return (
    <Station
      area="messages"
      icon={LuMessageSquareText}
      title={t("messages.title")}
      to={SETTINGS}
      settings={{ to: SETTINGS, text: t("messages.settings") }}
    >
      {!status ? (
        error ? (
          <Trouble>{t("failed")}</Trouble>
        ) : (
          <Skeleton className="h-32 w-full rounded-lg" />
        )
      ) : (
        <div className="flex flex-col gap-5 md:flex-row xl:flex-col">
          <div className="flex min-w-0 flex-1 flex-col gap-3 xl:flex-none">
            {!isReady && (
              <div className="flex flex-col items-start gap-3 text-muted-foreground">
                <p className="text-pretty">{t("messages.nothing")}</p>
                <Button asChild size="sm" variant="select">
                  <Link to={SETTINGS}>{t("messages.setUp")}</Link>
                </Button>
              </div>
            )}
            {isReady && !hasRules && (
              <p className="text-pretty text-muted-foreground">
                {t("messages.noRules")}{" "}
                <TextLink to={SETTINGS} text={t("messages.addRule")} />
              </p>
            )}
            {status.is_paused && <Paused until={status.paused_until} />}
            <ul className="flex flex-col gap-3">
              {CHANNELS.map(
                (channel) =>
                  status.channels[channel].is_ready && (
                    <ChannelRow
                      key={channel}
                      channel={channel}
                      status={status.channels[channel]}
                    />
                  ),
              )}
              {config?.mqtt.enabled && (
                <MqttRow
                  isConnected={stats?.service.mqtt_connected}
                  isBlocked={isMqttBlocked(config, stats)}
                />
              )}
            </ul>
          </div>
          {status.messages.length > 0 && (
            <div className="flex min-w-0 flex-1 flex-col gap-2 xl:flex-none">
              <h3 className="text-xs text-muted-foreground">
                {t("messages.last")}
              </h3>
              <ul className="flex flex-col gap-3">
                {status.messages.slice(0, LATEST).map((message, index) => (
                  <Sent
                    key={message.id}
                    className={index < FEW ? "" : "max-xl:hidden"}
                    message={message}
                  />
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </Station>
  );
}

function Paused({ until }: { until: number | null }) {
  const { t } = useTranslation(["views/pipeline"]);
  const timeText = useTimeText();

  return (
    <p className="flex items-center gap-2">
      <LuPause aria-hidden className="size-4 shrink-0 text-muted-foreground" />
      {until === null
        ? t("messages.paused")
        : t("messages.pausedUntil", { time: timeText(until, "moment") })}
    </p>
  );
}

type ChannelRowProps = {
  channel: Channel;
  status: ChannelStatus;
};

function ChannelRow({ channel, status }: ChannelRowProps) {
  const { t } = useTranslation(["views/pipeline"]);
  const { channelText, troubleText } = useRuleText();
  const timeText = useTimeText();
  const { is_blocked, problem, waiting, last_sent } = status;

  return (
    <Row
      icon={<ChannelIcon channel={channel} className="size-4" />}
      name={channelText(channel)}
      trouble={problem && !is_blocked && troubleText(channel, problem.trouble)}
    >
      {is_blocked
        ? t("messages.blocked")
        : problem
          ? t("messages.notSent")
          : waiting > 0
            ? t("messages.waiting", { count: waiting })
            : last_sent
              ? t("messages.sent", { time: timeText(last_sent, "moment") })
              : t("messages.ready")}
    </Row>
  );
}

type MqttRowProps = {
  isConnected?: boolean | null;
  /** Whether local mode keeps Frigate away from a broker on the internet. */
  isBlocked: boolean;
};

/** Home Assistant and others read there what's going on. */
function MqttRow({ isConnected, isBlocked }: MqttRowProps) {
  const { t } = useTranslation(["views/pipeline"]);

  return (
    <Row
      icon={<SiMqtt aria-hidden className="size-4" />}
      name={t("messages.mqtt")}
      trouble={
        isConnected === false && (
          <TextLink to={MQTT_SETTINGS} text={t("messages.mqttSettings")} />
        )
      }
    >
      {isBlocked
        ? t("messages.blocked")
        : isConnected === false
          ? t("messages.notConnected")
          : isConnected && t("messages.connected")}
    </Row>
  );
}

type RowProps = {
  icon: ReactNode;
  name: string;
  /** What's wrong, if anything is. */
  trouble?: ReactNode;
  /** How it's doing. */
  children: ReactNode;
};

function Row({ icon, name, trouble, children }: RowProps) {
  return (
    <li className="flex items-start gap-2.5">
      <span className="mt-0.5 shrink-0 text-muted-foreground">{icon}</span>
      <span className="min-w-0 flex-1">
        <span className="flex flex-wrap items-baseline justify-between gap-x-3">
          {name}
          <span className="flex items-center gap-1.5 text-xs tabular-nums text-muted-foreground">
            {trouble && (
              <FaTriangleExclamation
                aria-hidden
                className="size-3 shrink-0 text-yellow-500"
              />
            )}
            {children}
          </span>
        </span>
        {trouble && (
          <span className="block text-pretty text-xs text-muted-foreground">
            {trouble}
          </span>
        )}
      </span>
    </li>
  );
}

type SentProps = {
  className: string;
  message: SentMessage;
};

function Sent({ className, message }: SentProps) {
  const { title, text, time, picture, page } = message;

  return (
    <li className={cn("flex items-start gap-3", className)}>
      <MessagePicture path={picture} />
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <div className="flex items-baseline gap-3">
          {page ? (
            <Link
              className="min-w-0 flex-1 truncate rounded-sm font-medium hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-selected"
              title={title}
              to={page}
            >
              {title}
            </Link>
          ) : (
            <span className="min-w-0 flex-1 truncate font-medium" title={title}>
              {title}
            </span>
          )}
          <span className="shrink-0 text-xs tabular-nums text-muted-foreground">
            <TimeAgo time={time * 1000} dense />
          </span>
        </div>
        <p className="line-clamp-2 whitespace-pre-line text-pretty text-xs text-muted-foreground [overflow-wrap:anywhere]">
          {text}
        </p>
      </div>
    </li>
  );
}
