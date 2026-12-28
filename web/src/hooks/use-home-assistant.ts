import { useCallback } from "react";
import axios from "axios";
import useSWR from "swr";
import type { FrigateConfig } from "@/types/frigateConfig";
import type {
  BrokerLogin,
  BrokerResult,
  FoundHomeAssistant,
  HomeAssistantConfig,
  HomeAssistantStatus,
} from "@/types/homeAssistant";

const BUSY_INTERVAL = 2000;
const IDLE_INTERVAL = 10_000;

const getInterval = (status?: HomeAssistantStatus) =>
  !status || status.broker.state === "connecting"
    ? BUSY_INTERVAL
    : IDLE_INTERVAL;

/** How Home Assistant hears from Frigate, and what appears there. For admins only. */
export function useHomeAssistant() {
  const { data: config, mutate: mutateConfig } = useSWR<FrigateConfig>(
    "config",
    { revalidateOnFocus: false },
  );
  const {
    data: status,
    error,
    mutate,
  } = useSWR<HomeAssistantStatus>("home_assistant", {
    refreshInterval: getInterval,
  });

  /** Change some of the settings, which works at once. */
  const put = useCallback(
    async (config_data: Record<string, object>) => {
      await axios.put("config/set", { requires_restart: 0, config_data });
      await Promise.all([mutateConfig(), mutate()]);
    },
    [mutate, mutateConfig],
  );

  const save = useCallback(
    (home_assistant: Partial<HomeAssistantConfig>) => put({ home_assistant }),
    [put],
  );

  return { config, settings: config?.home_assistant, status, error, put, save };
}

export type HomeAssistant = ReturnType<typeof useHomeAssistant>;

/** Look for Home Assistant and brokers at home, which takes some seconds. */
export async function findHomeAssistant(): Promise<FoundHomeAssistant> {
  const { data } = await axios.post<FoundHomeAssistant>("home_assistant/find");
  return data;
}

/** Find out whether Frigate can use a broker, without saving anything. */
export async function testBroker(login: BrokerLogin): Promise<BrokerResult> {
  const { data } = await axios.post<{ result: BrokerResult }>(
    "home_assistant/test",
    login,
  );
  return data.result;
}
