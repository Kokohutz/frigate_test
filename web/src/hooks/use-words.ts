import useSWRImmutable from "swr/immutable";
import { prepareWords } from "@/lib/pictures/words";

/**
 * Get what somebody searches for ready on this device. That takes a few seconds the
 * first time, as it downloads a model, and usually less than one later.
 *
 * @param text Nothing happens without one
 */
export function useWords(text: string | undefined) {
  const { data, error, mutate } = useSWRImmutable(
    text ? ["words", text] : null,
    async ([, text]) => {
      await prepareWords(text);
      return true;
    },
    { shouldRetryOnError: false },
  );

  return {
    /** The server can look for it now. */
    isReady: !text || (data === true && !error),
    /** Neither this device nor another one could do it. */
    hasFailed: error !== undefined,
    /** Try again, also if the server has forgotten it in the meantime. */
    retry: () => void mutate(undefined, { revalidate: true }),
  };
}
