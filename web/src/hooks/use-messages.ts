import { useCallback } from "react";
import axios from "axios";
import useSWR from "swr";
import { shorten } from "@/lib/messages/rules";
import type { FrigateConfig } from "@/types/frigateConfig";
import type {
  Channel,
  ChannelSettings,
  ChatsAnswer,
  MessageRule,
  MessagesConfig,
  MessagesStatus,
  MessengerChannel,
  TestAnswer,
} from "@/types/messages";

const BUSY_INTERVAL = 2000;
const IDLE_INTERVAL = 15_000;

/** The first interval starts before there's an answer to go by. */
const getInterval = (status?: MessagesStatus) =>
  !status || isSending(status) ? BUSY_INTERVAL : IDLE_INTERVAL;

/** What can't be sent for a while is tried again less and less often. */
function isSending({ channels }: MessagesStatus): boolean {
  return Object.values(channels).some(
    ({ waiting, problem }) => waiting > 0 && !problem,
  );
}

/** What can be changed about the messages. A list or a value replaces the former one. */
export type MessagesChanges = Partial<
  Omit<MessagesConfig, "rules" | "channels">
> & {
  /** What's left out is as usual. */
  rules?: Partial<MessageRule>[];
  channels?: Partial<Record<MessengerChannel, ChannelSettings>>;
};

/** What becomes of the messages, and how to change what they are about. For admins only. */
export function useMessages() {
  const { data: config, mutate: mutateConfig } = useSWR<FrigateConfig>(
    "config",
    { revalidateOnFocus: false },
  );
  const {
    data: status,
    error,
    mutate,
  } = useSWR<MessagesStatus>("messages", { refreshInterval: getInterval });

  /** Change some of the settings, and get all of them as they are then. */
  const put = useCallback(
    async (config_data: Record<string, object>) => {
      await axios.put("config/set", { requires_restart: 0, config_data });
      // what's shown afterwards should be what's saved
      const [config] = await Promise.all([mutateConfig(), mutate()]);
      return config?.messages;
    },
    [mutate, mutateConfig],
  );

  const save = useCallback(
    (messages: MessagesChanges) => put({ messages }),
    [put],
  );

  /** Take a messenger away, also out of the section that was there before this one. */
  const removeChannel = useCallback(
    (channel: MessengerChannel) => {
      const nothing = { [channel]: null };
      return put({
        messages: { channels: nothing },
        event_router: { sinks: nothing },
      });
    },
    [put],
  );

  /** Change the rules as they are now, as others may have changed them, too. */
  const changeRules = useCallback(
    async (
      edit: (rules: MessageRule[]) => MessageRule[],
      others: MessagesChanges = {},
    ) => {
      const { rules = [] } = (await mutateConfig())?.messages ?? {};
      return save({ ...others, rules: edit(rules).map(shorten) });
    },
    [mutateConfig, save],
  );

  /** @param until When they go on, in seconds since 1970, or null if somebody does that */
  const pause = useCallback(
    async (is_paused: boolean, until: number | null = null) => {
      const { data } = await axios.post<MessagesStatus>("messages/pause", {
        is_paused,
        until,
      });
      mutate(data, { revalidate: false });
    },
    [mutate],
  );

  /** @param settings Of the channel, if they aren't saved yet */
  const test = useCallback(
    async (channel: Channel, settings: ChannelSettings = {}) => {
      const { data } = await axios.post<TestAnswer>("messages/test", {
        channel,
        settings,
      });
      mutate();
      return data;
    },
    [mutate],
  );

  return {
    config,
    settings: config?.messages,
    status,
    error,
    save,
    changeRules,
    removeChannel,
    pause,
    test,
  };
}

/** Ask Telegram who has written to a bot. */
export async function findChats(bot_token: string): Promise<ChatsAnswer> {
  const { data } = await axios.post<ChatsAnswer>("messages/telegram/chats", {
    bot_token,
  });
  return data;
}

export type Messages = ReturnType<typeof useMessages>;
