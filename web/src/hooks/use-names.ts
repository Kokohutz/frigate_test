import { useCallback } from "react";
import axios from "axios";
import { useTranslation } from "react-i18next";
import { toast, type ToastT } from "sonner";
import useSWR, { useSWRConfig } from "swr";
import useGlobalMutation from "@/hooks/use-global-mutate";
import type { Sighting } from "@/hooks/use-sightings";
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

/** Every list of names, how many have none, who those may be, and whose plates are known. */
const NAMES =
  /^(names|names\/sightings|sub_labels|people\/(groups|guesses|known)|plates\/(known|regulars))$/;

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

/** The lists of tracked objects, with those that get longer while somebody scrolls. */
const OBJECTS = /^(\$inf\$)?(@")?(events|event_ids)\b/;

/** Put names to objects wherever these are shown already. */
function useShowNames() {
  const update = useUpdate();
  const mutateAll = useGlobalMutation();

  return useCallback(
    ({ ids, name, scores }: Naming) => {
      const changed = new Set(ids);
      void mutateAll(
        (key) => OBJECTS.test(String(key)),
        (data: unknown) => withNamedObjects(data, changed, name, scores),
        { revalidate: false },
      );
      void update(/^review$/, (data) =>
        withNamedReviews(data, changed, name),
      ).then(() => update(/^review$/));
    },
    [mutateAll, update],
  );
}

/** Who some objects are. */
export type Naming = {
  ids: string[];
  /** Nothing to take their names away. That tells that these were wrong, except as an undo. */
  name: string;
  /** How certain it was for those who had got it by themselves. */
  scores?: Record<string, number>;
};

/** Put those together who are called the same. */
function groupByName(namings: Naming[]): Naming[] {
  const found = new Map<string, Naming>();

  for (const { ids, name, scores } of namings) {
    const known = found.get(name);
    found.set(name, {
      ids: [...(known?.ids ?? []), ...ids],
      name,
      scores: { ...known?.scores, ...scores },
    });
  }

  return [...found.values()];
}

type NamingOptions = {
  /** Some who have no name, and of whom somebody has just said that they aren't this one. */
  others?: string[];
  /** Whether there's no button to take it back. */
  isFinal?: boolean;
  /** @param former - What they are called again */
  onUndone?: (former: Naming[]) => void;
  /** Whose pictures somebody has in front of them. Their list takes care of itself. */
  shown?: string;
  /** Where to say that it's done. */
  position?: ToastT["position"];
};

/**
 * Save names, change them wherever they are shown, and offer to take that back.
 *
 * @returns Whether it could be saved
 */
function useSaveNames() {
  const { t } = useTranslation(["components/names", "common"]);
  const update = useUpdate();
  const showNames = useShowNames();
  const forgetParts = useForgetParts();

  return useCallback(
    async (
      namings: Naming[],
      {
        others = [],
        isFinal = false,
        onUndone,
        shown,
        position = "top-center",
      }: NamingOptions,
    ): Promise<boolean> => {
      const refused = { ids: others, name: namings[0].name };

      /** @returns What everybody was called before, or null if it doesn't work */
      const post = async (namings: Naming[], is_undo?: true) => {
        const former: Naming[] = [];

        try {
          for (const naming of namings) {
            const { data } = await axios.post<{ former: Naming[] }>("names", {
              ...naming,
              is_undo,
            });
            former.push(...data.former);
          }

          if (others.length > 0) {
            await axios.post("people/not", { ...refused, is_undo });
          }
        } catch {
          // a part of it may be saved
          void update(NAMES);
          toast.error(t("failed"), { position });
          return null;
        }

        namings.forEach(showNames);
        void forgetParts(is_undo ? undefined : shown);
        void update(NAMES);
        return groupByName(former);
      };

      const undo = async (former: Naming[]) => {
        if (await post(former, true)) {
          toast.success(t("undone"), { position });
          onUndone?.(former);
        }
      };

      const former = await post(namings);

      if (!former) {
        return false;
      }

      const [{ ids, name }] = namings;
      toast.success(
        name
          ? t("saved", { name, count: ids.length })
          : t("removed", { count: ids.length }),
        {
          position,
          action: isFinal
            ? undefined
            : {
                label: t("button.undo", { ns: "common" }),
                onClick: () => void undo(former),
              },
        },
      );
      return true;
    },
    [forgetParts, showNames, update, t],
  );
}

/** Tell that some objects are all the same person, animal, or thing. */
export function useGiveName() {
  const save = useSaveNames();

  return useCallback(
    (
      ids: string[],
      name: string,
      options: NamingOptions = {},
    ): Promise<boolean> => save([{ ids, name }], options),
    [save],
  );
}

type CheckNameOptions = Pick<NamingOptions, "onUndone" | "position"> & {
  /** Those of them who are somebody else. */
  wrong?: string[];
};

/** Tell whether a name is right that some of them have got by themselves. */
export function useCheckName() {
  const save = useSaveNames();

  return useCallback(
    (
      name: string,
      sightings: Sighting[],
      { wrong = [], ...options }: CheckNameOptions = {},
    ): Promise<boolean> => {
      const ids = sightings.map(({ id }) => id);
      const right = ids.filter((id) => !wrong.includes(id));

      return save(
        [
          { ids: right, name },
          { ids: wrong, name: "" },
        ].filter(({ ids }) => ids.length > 0),
        { ...options, shown: name },
      );
    },
    [save],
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
