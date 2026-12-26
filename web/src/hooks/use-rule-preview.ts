import axios from "axios";
import { useEffect, useState } from "react";
import type { MessageRule, RulePreview } from "@/types/messages";

/** Nobody is asked at every key and with every step of a slider, in milliseconds. */
const DELAY = 400;

/**
 * What a rule would have told in the last days.
 *
 * @param rule Null as long as something is missing
 * @param timezone The one that will be saved together with it, or an empty text
 */
export function useRulePreview(rule: MessageRule | null, timezone: string) {
  const [preview, setPreview] = useState<RulePreview | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [hasFailed, setHasFailed] = useState(false);
  // neither the name nor where it goes changes anything
  const body =
    rule &&
    JSON.stringify({
      rule: { ...rule, name: "preview", enabled: true, channels: [] },
      timezone,
    });

  useEffect(() => {
    if (!body) {
      setIsLoading(false);
      return;
    }

    const controller = new AbortController();
    setIsLoading(true);

    const timer = window.setTimeout(async () => {
      try {
        const { data } = await axios.post<RulePreview>(
          "messages/preview",
          JSON.parse(body),
          { signal: controller.signal },
        );
        setPreview(data);
        setHasFailed(false);
      } catch {
        if (controller.signal.aborted) {
          return;
        }

        setHasFailed(true);
      }

      setIsLoading(false);
    }, DELAY);

    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [body]);

  return { preview: body ? preview : null, isLoading, hasFailed };
}
