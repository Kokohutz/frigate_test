import { useCallback } from "react";
import axios from "axios";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import useSWR, { useSWRConfig } from "swr";
import { withNamedObjects, withNamedReviews } from "@/lib/names";

/** Somebody or something that has got a name, and when it was seen the last time. */
export type KnownName = {
  name: string;
  count: number;
  last_seen: number;
  last_id: string;
  camera: string;
};

/** The server needs a moment to note a name with the review items, in milliseconds. */
const SAVE_TIME = 3000;

/** The names that objects of this kind have already got, the one seen last first. */
export function useKnownNames(label: string, isWanted = true): KnownName[] {
  const { data } = useSWR<KnownName[]>(isWanted ? ["names", { label }] : null);
  return data ?? [];
}

/** Tell that some objects are all the same person, animal, or thing. */
export function useGiveName() {
  const { t } = useTranslation(["components/names"]);
  const { mutate } = useSWRConfig();

  return useCallback(
    async (ids: string[], name: string): Promise<boolean> => {
      try {
        await axios.post("names", { ids, name });
      } catch {
        toast.error(t("failed"), { position: "top-center" });
        return false;
      }

      const update = (
        path: RegExp,
        change?: (data: unknown) => unknown,
        revalidate = false,
      ) =>
        mutate(
          (key) => path.test(String(Array.isArray(key) ? key[0] : key)),
          change,
          { revalidate },
        );

      void update(/^(events|event_ids)\b/, (data) =>
        withNamedObjects(data, new Set(ids), name),
      );
      void update(/^review$/, (data) =>
        withNamedReviews(data, new Set(ids), name),
      );
      void update(/^(names|sub_labels)$/, (data) => data, true);
      // by then the server has noted it everywhere
      window.setTimeout(
        () => void update(/^(names|sub_labels|review)$/, (data) => data, true),
        SAVE_TIME,
      );
      toast.success(
        name
          ? t("saved", { name, count: ids.length })
          : t("removed", { count: ids.length }),
        { position: "top-center" },
      );
      return true;
    },
    [mutate, t],
  );
}
