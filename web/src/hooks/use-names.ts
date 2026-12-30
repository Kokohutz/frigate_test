import { useCallback } from "react";
import axios from "axios";
import { useTranslation } from "react-i18next";
import { toast, type ToastT } from "sonner";
import useSWR, { useSWRConfig } from "swr";
import { shorten } from "@/lib/messages/rules";
import { withNamedObjects, withNamedReviews, withNewName } from "@/lib/names";
import type { FrigateConfig } from "@/types/frigateConfig";

/** Somebody or something that has got a name, and when it was seen the last time. */
export type KnownName = {
  /** People, animals, vehicles, or the label of anything else. */
  kind: string;
  label: string;
  name: string;
  /** How often they were seen, as far as something is left of it. */
  count: number;
  last_seen: number | null;
  last_id: string | null;
  camera: string | null;
  /** A part of the address of their picture. */
  picture: string | null;
};

/**
 * The names that objects of this kind have already got, the one seen last first.
 *
 * @param label - What one of them is, or "all".
 */
export function useKnownNames(label: string, isWanted = true) {
  const { data, error, mutate } = useSWR<KnownName[]>(
    isWanted ? ["names", { label }] : null,
  );
  return {
    names: data ?? [],
    isLoading: isWanted && !data && !error,
    hasFailed: !!error && !data,
    retry: () => void mutate(),
  };
}

/** Every list of names, and how many have none. */
const NAMES = /^(names|names\/sightings|sub_labels)$/;

/** Change what's shown of the answers of the server, or else ask it again. */
function useUpdate() {
  const { mutate } = useSWRConfig();

  return useCallback(
    (path: RegExp, change?: (data: unknown) => unknown) => {
      const isMeant = (key: unknown) =>
        path.test(String(Array.isArray(key) ? key[0] : key));

      // a change to nothing would clear the page until there's an answer
      return change
        ? mutate(isMeant, change, { revalidate: false })
        : mutate(isMeant);
    },
    [mutate],
  );
}

/** Forget the later parts of long lists of sightings, except of who is shown now. */
function useForgetParts() {
  const { mutate } = useSWRConfig();

  return useCallback(
    (shown?: string) =>
      mutate(
        (key) =>
          Array.isArray(key) &&
          key[0] === "names/sightings" &&
          "before" in key[1] &&
          key[1].name !== shown,
        undefined,
        { revalidate: false },
      ),
    [mutate],
  );
}

type GiveNameOptions = {
  /** What they were all called until now, for those who make a mistake. */
  before?: string;
  onUndone?: () => void;
  /** Where to say that it's done. */
  position?: ToastT["position"];
};

/** Tell that some objects are all the same person, animal, or thing. */
export function useGiveName() {
  const { t } = useTranslation(["components/names", "common"]);
  const update = useUpdate();
  const forgetParts = useForgetParts();

  return useCallback(
    async function give(
      ids: string[],
      name: string,
      { before, onUndone, position = "top-center" }: GiveNameOptions = {},
    ): Promise<boolean> {
      const undo = () =>
        void give(ids, before!, { position }).then(
          (isDone) => isDone && onUndone?.(),
        );

      try {
        await axios.post("names", { ids, name });
      } catch {
        toast.error(t("failed"), { position });
        return false;
      }

      void update(/^(events|event_ids)\b/, (data) =>
        withNamedObjects(data, new Set(ids), name),
      );
      void update(/^review$/, (data) =>
        withNamedReviews(data, new Set(ids), name),
      ).then(() => update(/^review$/));
      void forgetParts(before);
      void update(NAMES);
      toast.success(
        name
          ? t("saved", { name, count: ids.length })
          : t("removed", { count: ids.length }),
        {
          position,
          action:
            before === undefined
              ? undefined
              : {
                  label: t("button.undo", { ns: "common" }),
                  onClick: undo,
                },
        },
      );
      return true;
    },
    [forgetParts, update, t],
  );
}

/**
 * Change what somebody is called wherever that is, and how they are shown.
 *
 * @param position - Where to say that it's done.
 */
export function useChangeName(position: ToastT["position"] = "top-center") {
  const { t } = useTranslation(["components/names"]);
  const { mutate } = useSWRConfig();
  const update = useUpdate();
  const forgetParts = useForgetParts();

  const post = useCallback(
    async (path: string, body: object, message: string) => {
      try {
        await axios.post(path, body);
      } catch {
        toast.error(t("failed"), { position });
        return false;
      }

      void forgetParts();
      await update(NAMES);
      void update(/^(events|event_ids|review)\b/);
      toast.success(message, { position });
      return true;
    },
    [forgetParts, position, t, update],
  );

  /** What waits for somebody should still know them. */
  const renameInRules = useCallback(
    async (name: string, new_name: string) => {
      const config = await mutate<FrigateConfig>("config");
      const rules = config?.messages?.rules ?? [];
      const renamed = rules.map((rule) => withNewName(rule, name, new_name));

      if (renamed.every((rule, i) => rule === rules[i])) {
        return;
      }

      try {
        await axios.put("config/set", {
          requires_restart: 0,
          config_data: { messages: { rules: renamed.map(shorten) } },
        });
        await mutate("config");
      } catch {
        toast.error(t("person.rulesFailed", { name }), { position });
      }
    },
    [position, mutate, t],
  );

  const rename = useCallback(
    async ({ label, name }: KnownName, new_name: string) => {
      const isDone = await post(
        "names/rename",
        { label, name, new_name },
        t("person.renamed", { name: new_name }),
      );

      if (isDone) {
        void renameInRules(name, new_name);
      }

      return isDone;
    },
    [post, renameInRules, t],
  );

  const forget = useCallback(
    ({ label, name }: KnownName) =>
      post("names/forget", { label, name }, t("person.forgotten", { name })),
    [post, t],
  );

  /** @param id - Of the tracked object whose picture shows them best. */
  const setPicture = useCallback(
    (id: string, name: string) =>
      post("names/picture", { id }, t("person.newPicture", { name })),
    [post, t],
  );

  return { rename, forget, setPicture };
}
