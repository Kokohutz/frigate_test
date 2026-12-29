import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuExternalLink, LuUndo2 } from "react-icons/lu";
import { Link, useNavigate } from "react-router-dom";
import { toast } from "sonner";
import useSWR from "swr";
import CameraTabs from "@/components/builder/CameraTabs";
import type { CardActions } from "@/components/builder/BlockCard";
import Chain from "@/components/builder/Chain";
import Feed from "@/components/builder/Feed";
import Shelf, { type BlockTrouble } from "@/components/builder/Shelf";
import StagePicture from "@/components/builder/StagePicture";
import TrialPanel from "@/components/builder/TrialPanel";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import { type Builder, type Draft, useBuilder } from "@/hooks/use-builder";
import { useBuilderText } from "@/hooks/use-builder-text";
import { useDocDomain } from "@/hooks/use-doc-domain";
import { useGroupStreams } from "@/hooks/use-group-streams";
import { usePageVisible } from "@/hooks/use-page-visible";
import { useSessionPersistence } from "@/hooks/use-session-persistence";
import { areaAt } from "@/lib/builder/areas";
import {
  type BlockKind,
  isArea,
  knownLabels,
  LOOKS,
  usualLabels,
} from "@/lib/builder/blocks";
import type { AreaCard, Card, Scope } from "@/lib/builder/cards";
import type { Settings } from "@/lib/builder/changes";
import type { DropTarget } from "@/lib/builder/drag";
import { judgeArea, type Outcome } from "@/lib/builder/trials";
import { loadWays } from "@/lib/builder/ways";
import type { Area } from "@/lib/paths/hits";
import { cn } from "@/lib/utils";

/** How long a test that's over stays on the picture, in milliseconds. */
const SHOWN_AFTER = { good: 3500, bad: 9000 };

const MORE = [
  { key: "manage", page: "cameraManagement" },
  { key: "video", page: "cameraFfmpeg" },
  { key: "motion", page: "cameraMotion" },
  { key: "turning", page: "cameraOnvif" },
  { key: "vpn", page: "vpnTunnels" },
] as const;

/** Settings of cameras to be put together from blocks, which are tested right away. */
export default function BuilderView() {
  const { t } = useTranslation(["views/builder"]);
  // the texts for the messages come from the hook itself, so they're set later
  const texts = useRef<{ cardText: (card: Card) => string }>({
    cardText: () => "",
  });

  const undoAction = useCallback(
    (undo: () => void) => ({
      action: { label: t("toast.undo"), onClick: undo },
    }),
    [t],
  );
  const builder = useBuilder({
    onSaved: (card, hasPassed, undo) =>
      toast.success(
        t(hasPassed ? "toast.saved" : "toast.savedAnyway", {
          block: texts.current.cardText(card),
        }),
        undoAction(undo),
      ),
    onRemoved: (what, card, undo) =>
      toast.success(
        t(`toast.${what}`, { block: texts.current.cardText(card) }),
        undoAction(undo),
      ),
    onUndone: () => toast.success(t("toast.undone")),
    onError: (message) => toast.error(t("toast.failed", { message })),
  });
  const { settings, hasFailed } = builder;

  if (hasFailed) {
    return (
      <div
        role="alert"
        className="flex flex-col items-start gap-3 py-4 text-sm"
      >
        <p>{t("loadFailed")}</p>
        <Button size="sm" onClick={builder.reload}>
          {t("retry")}
        </Button>
      </div>
    );
  }

  if (!settings) {
    return (
      <div className="flex justify-center py-16">
        <ActivityIndicator />
      </div>
    );
  }

  if (settings.cameras.length === 0) {
    return (
      <div className="flex max-w-prose flex-col items-start gap-3 p-1">
        <h3 className="text-lg font-semibold">{t("noCameras.title")}</h3>
        <p className="text-sm">{t("noCameras.description")}</p>
        <Button variant="select" asChild>
          <Link to="/settings?page=cameraManagement">{t("noCameras.add")}</Link>
        </Button>
      </div>
    );
  }

  return <Workbench builder={builder} settings={settings} texts={texts} />;
}

type WorkbenchProps = {
  builder: Builder;
  settings: Settings;
  texts: React.MutableRefObject<{ cardText: (card: Card) => string }>;
};

function Workbench({ builder, settings, texts }: WorkbenchProps) {
  const { t } = useTranslation(["views/builder"]);
  const { cameras, config } = settings;
  const { ruleText } = builder;
  const text = useBuilderText(ruleText);
  const navigate = useNavigate();
  const { getLocaleDocUrl } = useDocDomain();
  const isVisible = usePageVisible();
  const stage = useRef<HTMLDivElement>(null);

  const [stored, setStored] = useSessionPersistence<string>("builder-camera");
  const scope: Scope =
    stored === "*" && cameras.length > 1
      ? null
      : (cameras.find(({ name }) => name === stored) ?? cameras[0]).name;
  const [openId, setOpenId] = useState<string | null>(null);
  const [moving, setMoving] = useState<{
    card: AreaCard;
    outcome: Outcome;
  } | null>(null);

  useEffect(() => {
    texts.current = text;
  }, [text, texts]);

  const setScope = useCallback(
    (scope: Scope) => {
      setStored(scope ?? "*");
      setOpenId(null);
      setMoving(null);
    },
    [setStored],
  );

  const shown = useMemo(
    () => cameras.filter(({ name }) => scope === null || name === scope),
    [cameras, scope],
  );
  const { streams, handleError, reset } = useGroupStreams(
    shown,
    "default",
    isVisible,
  );
  const { data: ways = [] } = useSWR(
    scope && ["builder-ways", scope],
    () => loadWays(scope!),
    { revalidateOnFocus: false },
  );
  const movement = (scope && builder.lastDay?.[scope]?.movement) || NOTHING;

  const cards = builder.getCards(scope);
  const areas = cards
    .filter(isAreaCard)
    .map((card) =>
      moving?.card.id === card.id ? { ...card, area: moving.card.area } : card,
    );
  const badAreas = new Set(
    areas
      .filter((card) =>
        moving?.card.id === card.id
          ? moving.outcome.state === "bad"
          : builder.getDraft(scope, card)?.state === "bad",
      )
      .map(({ id }) => id),
  );

  const { data: processor } = useSWR<{ missing: string[] }>(
    "hardware/processor",
    { revalidateOnFocus: false },
  );
  const known = knownLabels(config);
  const troubles: Partial<Record<BlockKind, BlockTrouble>> = {
    ...(processor && processor.missing.length > 0 ? { faces: "avx" } : {}),
    ...Object.fromEntries(
      LOOKS.filter((look) => usualLabels(look, known).length === 0).map(
        (look) => [look, "model"],
      ),
    ),
  };
  const used = new Set<BlockKind>(
    cards
      .filter((card) => {
        const draft = builder.getDraft(scope, card);
        return !draft || draft.isSaved;
      })
      .map(({ kind }) => kind),
  );

  if (config.face_recognition.enabled) {
    used.add("faces");
  }

  /** On a phone, the picture may be out of sight. */
  const showStage = () =>
    requestAnimationFrame(() => {
      const box = stage.current?.getBoundingClientRect();

      if (box && (box.top < 0 || box.bottom > window.innerHeight)) {
        stage.current?.scrollIntoView({ block: "start" });
      }
    });

  const showCard = (id: string) => {
    setOpenId(id);
    // it has to be open to know how high it is
    requestAnimationFrame(() =>
      document
        .querySelector(`[data-card="${CSS.escape(id)}"]`)
        ?.scrollIntoView({ block: "center", behavior: "smooth" }),
    );
  };

  const showTrouble = (trouble: BlockTrouble) =>
    toast.info(t(`cant.${trouble}Why`));

  const add = async (kind: BlockKind, target: Scope, area?: Area) => {
    if (target !== scope) {
      setScope(target);
    }

    const existing =
      isArea(kind) || kind === "message"
        ? undefined
        : builder.getCards(target).find((card) => card.kind === kind);

    // it's only tested again if it's there already
    if (existing && !existing.onlyOn) {
      setOpenId(existing.id);
      showStage();
      void builder.test(target, existing);
      return;
    }

    showStage();
    const card = existing
      ? { ...existing, onlyOn: undefined }
      : await builder.add(kind, target, area);

    if (card) {
      setOpenId(card.id);

      if (existing) {
        void builder.update(target, card);
      }
    }
  };

  const press = (kind: BlockKind) => {
    const existing = cards.filter((card) => card.kind === kind);

    if (kind === "faces") {
      navigate(FACES_PAGE);
    } else if (scope === null && isArea(kind)) {
      toast.info(t("drop.chooseCamera"));
    } else if (existing.length > 0) {
      setOpenId(existing[0].id);
      requestAnimationFrame(() =>
        document
          .querySelector(`[data-card="${CSS.escape(existing[0].id)}"]`)
          ?.scrollIntoView({ block: "nearest" }),
      );
    } else {
      void add(kind, scope);
    }
  };

  const drop = (kind: BlockKind, target: DropTarget | null) => {
    if (!target) {
      toast.info(t("drop.missed"));
    } else if (kind === "faces") {
      navigate(FACES_PAGE);
    } else if (isArea(kind)) {
      if (target.scope === null) {
        toast.info(t("drop.oneCamera"));
      } else {
        void add(
          kind,
          target.scope,
          target.place ? areaAt(kind, target.place) : undefined,
        );
      }
    } else {
      // next to each other, the pictures stand for all of them
      const isForAll = scope === null && target.place !== null;
      void add(kind, isForAll ? null : target.scope);
    }
  };

  const move = (card: AreaCard, area: Area, isDone: boolean) => {
    const moved = { ...card, area };

    if (openId !== card.id) {
      setOpenId(card.id);
    }

    if (isDone) {
      setMoving(null);

      // a mere click changes nothing
      if (
        JSON.stringify(settledArea(cards, card.id)) !== JSON.stringify(area)
      ) {
        void builder.update(scope, moved);
      }
    } else {
      setMoving({ card: moved, outcome: judgeArea(moved, ways, movement) });
    }
  };

  const actions: CardActions = {
    onChange: (card) => void builder.update(scope, card),
    onTest: (card) => {
      const draft = builder.getDraft(scope, card);
      void (draft && !draft.isSaved
        ? builder.update(scope, card)
        : builder.test(scope, card));
    },
    onAnswer: (card, hasArrived) =>
      void builder.answer(scope, card, hasArrived),
    onSaveAnyway: (card) => void builder.saveAnyway(scope, card),
    onDiscard: (card) => builder.forget(scope, card),
    onFix: (card, fix) => {
      if (fix.kind === "days" && card.kind === "record") {
        void builder.update(scope, { ...card, days: fix.days });
      } else if (fix.kind === "place" && isAreaCard(card)) {
        void builder.update(scope, { ...card, area: fix.area });
      } else if (fix.kind === "channel" && card.kind === "message") {
        const channels = card.rule.channels.filter(
          (channel) => channel !== fix.without,
        );
        void builder.update(scope, {
          ...card,
          rule: { ...card.rule, channels },
        });
      } else if (fix.kind === "people") {
        builder.forget(scope, card);
        void add("people", scope);
      }
    },
    onRemove: (card) => void builder.remove(scope, card),
    onShare: (card) => void builder.share(scope!, card),
  };

  const trial = useLatestTrial(builder.drafts, scope);
  const trialText = trial && {
    id: trial.card.id,
    kind: trial.card.kind,
    title: text.cardText(trial.card),
    state: trial.state,
    isAtTop: isAreaCard(trial.card) && isLow(trial.card.area),
    share: trial.share,
    text:
      trial.state === "building" || trial.state === "testing"
        ? [trial.step && t(`step.${trial.step}`), trial.detail]
            .filter(Boolean)
            .join(" ")
        : trial.outcome
          ? text.findingText(
              trial.card,
              trial.outcome.finding,
              scope,
              trial.card.kind === "record" ? trial.card.days : 0,
            )
          : "",
  };

  return (
    <div className="[container-type:inline-size]">
      <div
        className={cn(
          "flex flex-col gap-4 md:pr-4",
          "[@container_(min-width:640px)]:grid [@container_(min-width:640px)]:items-start [@container_(min-width:640px)]:gap-x-6 [@container_(min-width:640px)_and_(max-width:999px)]:grid-cols-[11.5rem_minmax(0,1fr)]",
          "[@container_(min-width:1000px)]:grid-cols-[11.5rem_minmax(0,1fr)_21rem]",
        )}
      >
        <div className="flex min-w-0 flex-col gap-3 [@container_(min-width:1000px)]:sticky [@container_(min-width:1000px)]:top-0 [@container_(min-width:640px)]:col-start-2 [@container_(min-width:640px)]:row-start-1">
          <CameraTabs
            cameras={cameras}
            scope={scope}
            cameraText={ruleText.cameraText}
            onChange={setScope}
          />
          <div
            ref={stage}
            className={cn(
              "scroll-mt-2",
              scope === null &&
                shown.length > 1 &&
                "grid grid-cols-1 gap-2 [@container_(min-width:480px)]:grid-cols-2",
            )}
          >
            {shown.map((camera, i) => (
              <StagePicture
                key={camera.name}
                camera={camera}
                name={ruleText.cameraText(camera.name)}
                stream={streams[camera.name]}
                isAlone={scope !== null}
                isVisible={isVisible}
                areas={areas}
                badAreas={badAreas}
                ways={ways}
                movement={movement}
                trial={i === 0 && !moving ? trialText : null}
                text={text}
                onMove={move}
                onError={handleError}
                onReset={reset}
              />
            ))}
          </div>
          {/* on a phone, it would cover what it's about */}
          <div className="grid min-h-[5.5rem] [@container_(min-width:640px)]:min-h-0">
            {trialText && !moving && (
              <button
                type="button"
                className="col-start-1 row-start-1 rounded-lg text-left outline-none focus-visible:ring-2 focus-visible:ring-selected focus-visible:ring-offset-2 focus-visible:ring-offset-background [@container_(min-width:640px)]:hidden"
                aria-label={t("stage.toCard", { name: trialText.title })}
                onClick={() => showCard(trialText.id)}
              >
                <TrialPanel {...trialText} className="bg-neutral-900" />
              </button>
            )}
            <div
              className={cn(
                "col-start-1 row-start-1 flex items-start justify-between gap-3",
                trialText &&
                  !moving &&
                  "invisible [@container_(min-width:640px)]:visible",
              )}
            >
              <p className="text-pretty text-sm text-muted-foreground">
                {scope === null
                  ? t("stage.hintAll")
                  : areas.length > 0
                    ? t("stage.hintAreas")
                    : t("stage.hintEmpty")}
              </p>
              <Button
                size="sm"
                className="shrink-0 gap-2"
                disabled={!builder.canUndo}
                onClick={() => void builder.undo()}
              >
                <LuUndo2 aria-hidden className="size-4" />
                {t("stage.undo")}
              </Button>
            </div>
          </div>
          <Feed
            config={config}
            scope={scope}
            notes={builder.notes}
            text={text}
            ruleText={ruleText}
          />
        </div>
        <div className="min-w-0 [@container_(min-width:1000px)]:col-start-3 [@container_(min-width:1000px)]:row-start-1 [@container_(min-width:640px)_and_(max-width:999px)]:col-start-2">
          <Chain
            {...actions}
            builder={builder}
            settings={settings}
            scope={scope}
            cards={cards}
            text={text}
            ways={ways}
            movement={movement}
            moving={moving && { id: moving.card.id, outcome: moving.outcome }}
            openId={openId}
            onOpen={setOpenId}
            onSetup={(setup) => {
              showStage();
              void builder.addSetup(setup, scope, ({ id }) => setOpenId(id));
            }}
          />
          <nav
            aria-label={t("more.title")}
            className="mt-4 flex flex-wrap gap-x-4 gap-y-1 border-t border-secondary pt-3 text-sm"
          >
            <span className="w-full font-medium">{t("more.title")}</span>
            {MORE.map(({ key, page }) => (
              <Link
                key={key}
                to={`/settings?page=${page}`}
                className="inline-flex min-h-8 items-center font-medium text-selected hover:underline"
              >
                {t(`more.${key}`)}
              </Link>
            ))}
            <Link
              to={getLocaleDocUrl("configuration/camera_blocks")}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex min-h-8 items-center gap-1 font-medium text-selected hover:underline"
            >
              {t("more.guide")}
              <LuExternalLink aria-hidden className="size-3.5" />
            </Link>
          </nav>
        </div>
        <div className="contents [@container_(min-width:640px)]:sticky [@container_(min-width:640px)]:top-0 [@container_(min-width:640px)]:col-start-1 [@container_(min-width:640px)]:row-span-2 [@container_(min-width:640px)]:row-start-1 [@container_(min-width:640px)]:block">
          <Shelf
            used={used}
            troubles={troubles}
            onPress={press}
            onDrop={drop}
            onTrouble={showTrouble}
          />
        </div>
      </div>
    </div>
  );
}

const NOTHING = {};
const FACES_PAGE = "/settings?page=integrationFaceRecognition";

function isAreaCard(card: Card): card is AreaCard {
  return isArea(card.kind);
}

/** Whether something at the bottom of the picture would cover it. */
function isLow(area: Area): boolean {
  return Math.max(...area.map(([, y]) => y)) > 0.7;
}

function settledArea(cards: Card[], id: string): Area | null {
  const card = cards.find((card) => card.id === id);
  return card && isAreaCard(card) ? card.area : null;
}

/** The test that was started last, until a moment after it's over. */
function useLatestTrial(
  drafts: ReadonlyMap<string, Draft>,
  scope: Scope,
): Draft | null {
  const latest = [...drafts.values()]
    .filter((draft) => draft.scope === scope)
    .reduce<Draft | null>(
      (best, draft) => (!best || draft.run > best.run ? draft : best),
      null,
    );
  const [hidden, setHidden] = useState("");
  const key = latest ? `${latest.run}-${latest.state}` : "";

  useEffect(() => {
    if (latest?.state !== "good" && latest?.state !== "bad") {
      return;
    }

    const timer = window.setTimeout(
      () => setHidden(key),
      SHOWN_AFTER[latest.state],
    );
    return () => window.clearTimeout(timer);
  }, [key, latest?.state]);

  return latest && key !== hidden ? latest : null;
}
