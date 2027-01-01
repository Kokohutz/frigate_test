import axios from "axios";
import union from "lodash/union";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import useSWR from "swr";
import { useRuleText } from "@/hooks/use-rule-text";
import { findPlace } from "@/lib/builder/areas";
import {
  type BlockKind,
  isArea,
  isLook,
  type Setup,
} from "@/lib/builder/blocks";
import {
  type Card,
  type LastDay,
  readCards,
  type SavedSettings,
  type Scope,
} from "@/lib/builder/cards";
import {
  type Change,
  changeCard,
  removeCard,
  type Settings,
  shareCard,
  topicsOf,
} from "@/lib/builder/changes";
import {
  newArea,
  newLook,
  newMessage,
  newRecord,
  newSounds,
} from "@/lib/builder/new-cards";
import {
  endRecordTrials,
  type Outcome,
  type Step,
  tryCard,
  wait,
} from "@/lib/builder/trials";
import { loadWays } from "@/lib/builder/ways";
import type { Area } from "@/lib/paths/hits";
import type { FrigateConfig } from "@/types/frigateConfig";
import type { MessagesStatus } from "@/types/messages";
import type { SoundsState } from "@/types/sounds";
import { isReplayCamera } from "@/utils/cameraUtil";

export type DraftState = "building" | "testing" | "good" | "bad" | "ask";

/** A card whose test is running, or was just now. */
export type Draft = {
  scope: Scope;
  card: Card;
  state: DraftState;
  step?: Step;
  /** How much of the test is done. */
  share: number;
  detail?: string;
  outcome?: Outcome;
  isSaved: boolean;
  /** Differs for each run. */
  run: number;
};

/** Something that has happened to a block. */
export type Note = {
  id: number;
  time: number;
  scope: Scope;
  card: Card;
  what: "saved" | "passed" | "failed" | "removed" | "shared";
};

/** How to take changes back, the last one first. */
type Undo = { config_data: Record<string, unknown>; update_topics: string[] };

/** So that it can be seen how a block is put in place, in milliseconds. */
const BUILD_TIME = 500;
const MAX_NOTES = 20;
const MAX_UNDOS = 50;

export function keyOf(scope: Scope, { id }: Pick<Card, "id">): string {
  return `${scope ?? "*"}|${id}`;
}

/** Without what a profile changes for a while, as that isn't what's edited here. */
function withoutProfiles(config: FrigateConfig): FrigateConfig {
  return {
    ...config,
    cameras: Object.fromEntries(
      Object.entries(config.cameras).map(([name, camera]) => [
        name,
        { ...camera, ...camera.base_config },
      ]),
    ),
  };
}

function toSettings(config: FrigateConfig, saved: SavedSettings): Settings {
  const base = withoutProfiles(config);
  return {
    config: base,
    saved,
    cameras: Object.values(base.cameras)
      .filter(({ enabled, name }) => enabled && !isReplayCamera(name))
      .sort((a, b) => a.ui.order - b.ui.order),
  };
}

type Notify = {
  /** Something is saved, and can be taken back. */
  onSaved: (card: Card, hasPassed: boolean, undo: () => void) => void;
  onRemoved: (what: "removed" | "shared", card: Card, undo: () => void) => void;
  onUndone: () => void;
  onError: (message: string) => void;
};

/**
 * The settings of cameras as cards. Each change is tried out first, and saved as soon
 * as that worked.
 */
export function useBuilder(notify: Notify) {
  const { t } = useTranslation(["views/builder"]);
  const { data: config, mutate: mutateConfig } = useSWR<FrigateConfig>(
    "config",
    { revalidateOnFocus: false },
  );
  const {
    data: saved,
    error,
    mutate: mutateSaved,
  } = useSWR<SavedSettings>("builder/settings", { revalidateOnFocus: false });
  const { data: lastDay } = useSWR<LastDay>("builder/last_day", {
    revalidateOnFocus: false,
  });
  const { data: status } = useSWR<MessagesStatus>("messages");
  const { data: sounds, isLoading: isAsking } = useSWR<SoundsState>("sounds", {
    revalidateOnFocus: false,
  });
  const ruleText = useRuleText(config);

  const [drafts, setDrafts] = useState<ReadonlyMap<string, Draft>>(new Map());
  const [notes, setNotes] = useState<Note[]>([]);
  const [undos, setUndos] = useState<Undo[][]>([]);
  /** The cameras that were heard here, which the last recording may not know yet. */
  const [heard, setHeard] = useState<string[]>([]);
  const runs = useRef(new Map<string, AbortController>());
  const counter = useRef(0);
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  const undoStack = useRef<Undo[][]>([]);

  const settings = useMemo(
    () => (config && saved ? toSettings(config, saved) : null),
    [config, saved],
  );

  const silent = useMemo(
    () =>
      Object.keys(config?.cameras ?? {}).filter(
        (name) =>
          !heard.includes(name) &&
          // rather show a card a moment later than take it away again
          (isAsking || sounds?.microphones[name] === false),
      ),
    [config, heard, isAsking, sounds],
  );

  // functions that go on for a while need what's there by then
  const now = { settings, lastDay, status, silent, notify, ruleText };
  const latest = useRef(now);
  latest.current = now;
  const draftsNow = useRef(drafts);

  const changeDrafts = useCallback(
    (edit: (drafts: Map<string, Draft>) => void) => {
      const next = new Map(draftsNow.current);
      edit(next);
      draftsNow.current = next;
      setDrafts(next);
    },
    [],
  );

  const note = useCallback((scope: Scope, card: Card, what: Note["what"]) => {
    setNotes((notes) =>
      [
        { id: ++counter.current, time: Date.now() / 1000, scope, card, what },
        ...notes,
      ].slice(0, MAX_NOTES),
    );
  }, []);

  useEffect(() => {
    const all = runs.current;
    return () => all.forEach((run) => run.abort());
  }, []);

  const refresh = useCallback(async (): Promise<Settings> => {
    const [config, saved] = await Promise.all([mutateConfig(), mutateSaved()]);
    const settings = toSettings(config!, saved!);
    // whatever comes next doesn't have to wait until it's shown
    latest.current = { ...latest.current, settings };
    return settings;
  }, [mutateConfig, mutateSaved]);

  /** Write one change after the other, each on top of what's there by then. */
  const write = useCallback(
    (makeChange: (settings: Settings) => Change): Promise<Undo> => {
      const work = async () => {
        const change = makeChange(await refresh());
        const update_topics = topicsOf(change);
        const { data } = await axios.put<{
          undo: Record<string, unknown>;
        }>("config/set", {
          requires_restart: 0,
          config_data: change.config_data,
          update_topics,
          undoable: true,
        });
        await refresh();
        return { config_data: data.undo, update_topics };
      };
      const result = queue.current.then(work);
      queue.current = result.catch(() => undefined);
      return result;
    },
    [refresh],
  );

  const showUndos = useCallback((next: Undo[][]) => {
    undoStack.current = next.slice(-MAX_UNDOS);
    setUndos(undoStack.current);
  }, []);

  /** @param group The changes that are taken back together with this one */
  const remember = useCallback(
    (undo: Undo, group?: Undo[]) => {
      if (group && undoStack.current.includes(group)) {
        group.push(undo);
        showUndos([...undoStack.current]);
        return;
      }

      const step = group ?? [];
      step.push(undo);
      showUndos([...undoStack.current, step]);
    },
    [showUndos],
  );

  const undo = useCallback(async () => {
    const step = undoStack.current.at(-1);

    if (!step) {
      return;
    }

    showUndos(undoStack.current.slice(0, -1));
    // whatever is running was about the former settings
    runs.current.forEach((run) => run.abort());
    runs.current.clear();
    changeDrafts((drafts) => drafts.clear());

    const work = async () => {
      for (const undo of [...step].reverse()) {
        await axios.put("config/set", {
          requires_restart: 0,
          undoable: true,
          ...undo,
        });
      }

      await refresh();
    };
    const result = queue.current.then(work);
    queue.current = result.catch(() => undefined);

    try {
      await result;
      latest.current.notify.onUndone();
    } catch (error) {
      latest.current.notify.onError(messageOf(error));
    }
  }, [changeDrafts, refresh, showUndos]);

  const save = useCallback(
    async (key: string, group?: Undo[]) => {
      const draft = draftsNow.current.get(key);

      if (!draft) {
        return;
      }

      const { scope, card, outcome } = draft;
      const suggestedName =
        card.kind === "message"
          ? latest.current.ruleText.suggestName(card.rule)
          : "";
      const step = await write((settings) =>
        changeCard(settings, scope, card, suggestedName),
      );
      remember(step, group);
      changeDrafts((drafts) => {
        const now = drafts.get(key);

        // somebody may have changed it once more meanwhile
        if (now?.run !== draft.run) {
          return;
        }

        if (card.kind === "message" && !card.rule.name) {
          // it has got its name when it was saved
          const rule = latest.current.settings?.config.messages?.rules.at(-1);
          drafts.delete(key);

          if (rule) {
            const saved = { ...card, id: `message:${rule.name}`, rule };
            drafts.set(keyOf(scope, saved), {
              ...now,
              card: saved,
              state: "good",
              isSaved: true,
            });
          }
          return;
        }

        drafts.set(key, { ...now, state: "good", isSaved: true });
      });
      note(scope, card, "saved");

      if (!group) {
        latest.current.notify.onSaved(card, outcome?.state === "good", undo);
      }
    },
    [changeDrafts, note, remember, undo, write],
  );

  /**
   * Try a card, and save it if that works.
   *
   * @param isNew Whether there's something to save at all
   * @returns Whether it works
   */
  const run = useCallback(
    async (
      scope: Scope,
      card: Card,
      isNew: boolean,
      group?: Undo[],
    ): Promise<boolean> => {
      const key = keyOf(scope, card);
      const controller = new AbortController();
      const { signal } = controller;
      const id = ++counter.current;
      runs.current.get(key)?.abort();
      runs.current.set(key, controller);

      const update = (changes: Partial<Draft>) => {
        if (!signal.aborted) {
          changeDrafts((drafts) => {
            const draft = drafts.get(key);

            if (draft?.run === id) {
              drafts.set(key, { ...draft, ...changes });
            }
          });
        }
      };

      changeDrafts((drafts) =>
        drafts.set(key, {
          scope,
          card,
          state: isNew ? "building" : "testing",
          share: 0,
          isSaved: !isNew,
          run: id,
        }),
      );

      const { settings, lastDay } = latest.current;

      if (!settings) {
        return false;
      }

      const cameras = settings.cameras.filter(
        ({ name }) => scope === null || name === scope,
      );

      try {
        if (isNew) {
          await wait(BUILD_TIME, signal);
        }

        update({ state: "testing" });
        const outcome = await tryCard(card, {
          settings,
          scope,
          cameras,
          lastDay,
          loadWays: () => loadWays(cameras[0].name),
          signal,
          onStep: (step, share, detail) => update({ step, share, detail }),
        });
        signal.throwIfAborted();
        const { finding } = outcome;

        if (finding.kind === "sound") {
          setHeard((heard) => union(heard, finding.cameras));
        }

        const isWorthIt = outcome.state === "good" && isNew;
        update({
          state: isWorthIt ? "testing" : outcome.state,
          outcome,
          share: 1,
        });

        if (isWorthIt) {
          await save(key, group);
        } else if (outcome.state !== "ask") {
          note(scope, card, outcome.state === "good" ? "passed" : "failed");
        }

        return outcome.state === "good";
      } catch (error) {
        if (!signal.aborted) {
          update({
            state: "bad",
            share: 1,
            outcome: {
              state: "bad",
              finding: { kind: "error", message: messageOf(error) },
            },
          });
          note(scope, card, "failed");
        }

        return false;
      } finally {
        if (card.kind === "record") {
          endRecordTrials(cameras.filter(({ record }) => !record.enabled));
        }

        if (runs.current.get(key) === controller) {
          runs.current.delete(key);
        }
      }
    },
    [changeDrafts, note, save],
  );

  const makeCard = useCallback(
    async (
      kind: BlockKind,
      scope: Scope,
      at?: Area | null,
    ): Promise<Card | null> => {
      const { settings, lastDay, status } = latest.current;

      if (!settings) {
        return null;
      }

      if (isLook(kind)) {
        return newLook(settings, scope, kind);
      }

      if (isArea(kind)) {
        const camera = settings.config.cameras[scope!];
        const place =
          at ??
          findPlace(
            kind,
            await loadWays(camera.name).catch(() => []),
            lastDay?.[camera.name]?.movement ?? {},
            camera.detect.width / camera.detect.height,
          );
        return newArea(settings, kind, place, (number) =>
          number > 1
            ? t(`areaName.${kind}Number`, { number })
            : t(`areaName.${kind}`),
        );
      }

      switch (kind) {
        case "sounds":
          return newSounds(settings, scope);
        case "record":
          return newRecord(settings, scope);
        case "message":
          return newMessage(settings, scope, status);
        default:
          return null;
      }
    },
    [t],
  );

  /** @param at Where somebody has dropped an area, or else it finds its place */
  const add = useCallback(
    async (kind: BlockKind, scope: Scope, at?: Area | null) => {
      const card = await makeCard(kind, scope, at);

      if (card) {
        void run(scope, card, true);
      }

      return card;
    },
    [makeCard, run],
  );

  /** Put several blocks in place, which can be taken back in one go. */
  const addSetup = useCallback(
    async ({ kinds }: Setup, scope: Scope, onCard: (card: Card) => void) => {
      const group: Undo[] = [];

      for (const kind of kinds) {
        const { settings, silent } = latest.current;
        const isThere =
          kind !== "message" &&
          !!settings &&
          readCards(
            settings.config,
            settings.saved,
            scope,
            settings.cameras,
            silent,
          ).some((card) => card.kind === kind);
        const card = isThere ? null : await makeCard(kind, scope);

        if (card) {
          onCard(card);

          if (!(await run(scope, card, true, group))) {
            return;
          }
        }
      }
    },
    [makeCard, run],
  );

  const forget = useCallback(
    (scope: Scope, card: Card) => {
      const key = keyOf(scope, card);
      runs.current.get(key)?.abort();
      changeDrafts((drafts) => drafts.delete(key));
    },
    [changeDrafts],
  );

  const change = useCallback(
    async (
      what: "removed" | "shared",
      scope: Scope,
      card: Card,
      makeChange: (settings: Settings) => Change,
    ) => {
      try {
        remember(await write(makeChange));
        note(scope, card, what);
        latest.current.notify.onRemoved(what, card, undo);
      } catch (error) {
        latest.current.notify.onError(messageOf(error));
      }
    },
    [note, remember, undo, write],
  );

  const remove = useCallback(
    (scope: Scope, card: Card) => {
      forget(scope, card);
      return change("removed", scope, card, (settings) =>
        removeCard(settings, scope, card),
      );
    },
    [change, forget],
  );

  /** Let a camera do the same as all others again. */
  const share = useCallback(
    (camera: string, card: Card) => {
      forget(camera, card);
      return change("shared", camera, card, () => shareCard(camera, card));
    },
    [change, forget],
  );

  const saveAnyway = useCallback(
    async (scope: Scope, card: Card) => {
      try {
        await save(keyOf(scope, card));
      } catch (error) {
        latest.current.notify.onError(messageOf(error));
      }
    },
    [save],
  );

  /** Somebody has looked whether the test message is there. */
  const answer = useCallback(
    async (scope: Scope, { id }: Card, hasArrived: boolean) => {
      const key = keyOf(scope, { id });
      const draft = draftsNow.current.get(key);

      if (draft?.card.kind !== "message") {
        return;
      }

      const { card, isSaved } = draft;
      const outcome: Outcome = hasArrived
        ? {
            state: "good",
            finding: { kind: "arrived", channels: draft.card.rule.channels },
          }
        : {
            state: "bad",
            finding: { kind: "notArrived" },
            fix: { kind: "page", page: "messages" },
            canSave: true,
          };
      changeDrafts((drafts) =>
        drafts.set(key, { ...draft, state: outcome.state, outcome }),
      );

      if (hasArrived && !isSaved) {
        await saveAnyway(scope, card);
      } else {
        note(scope, card, hasArrived ? "passed" : "failed");
      }
    },
    [changeDrafts, note, saveAnyway],
  );

  const getCards = useCallback(
    /** @param withRefused Whether to show what didn't pass its test, too */
    (scope: Scope, withRefused = true): Card[] => {
      if (!settings) {
        return [];
      }

      const cards = readCards(
        settings.config,
        settings.saved,
        scope,
        settings.cameras,
        silent,
      );
      const result = cards.map((card) => {
        const draft = drafts.get(keyOf(scope, card));
        // a draft that isn't saved yet shows what it will be
        return draft && !draft.isSaved && (withRefused || !isRefused(draft))
          ? { ...draft.card, origin: card.origin }
          : card;
      });

      for (const draft of drafts.values()) {
        if (
          draft.scope === scope &&
          !draft.isSaved &&
          (withRefused || !isRefused(draft)) &&
          !cards.some(({ id }) => id === draft.card.id)
        ) {
          result.push(draft.card);
        }
      }

      return result;
    },
    [drafts, settings, silent],
  );

  return {
    settings,
    lastDay,
    status,
    ruleText,
    hasFailed: !!error,
    reload: () => void mutateSaved(),
    drafts,
    notes,
    canUndo: undos.length > 0,
    getCards,
    getDraft: (scope: Scope, card: Card) => drafts.get(keyOf(scope, card)),
    add,
    addSetup,
    /** Change something about a card. */
    update: (scope: Scope, card: Card) => run(scope, card, true),
    test: (scope: Scope, card: Card) => run(scope, card, false),
    forget,
    remove,
    share,
    saveAnyway,
    answer,
    undo,
  };
}

export type Builder = ReturnType<typeof useBuilder>;

function isRefused({ state }: Draft): boolean {
  return state === "bad";
}

function messageOf(error: unknown): string {
  if (axios.isAxiosError<{ message?: string }>(error)) {
    return error.response?.data?.message ?? error.message;
  }

  return error instanceof Error ? error.message : String(error);
}
