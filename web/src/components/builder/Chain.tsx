import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { type Builder, keyOf } from "@/hooks/use-builder";
import type { BuilderText } from "@/hooks/use-builder-text";
import { judgeIgnored, judgeZone, type Movement } from "@/lib/builder/areas";
import {
  BLOCK_GROUPS,
  type BlockKind,
  groupOf,
  isLook,
  knownLabels,
  type Setup,
} from "@/lib/builder/blocks";
import type { Card, Scope } from "@/lib/builder/cards";
import { countLastDay, type Outcome } from "@/lib/builder/trials";
import type { Settings } from "@/lib/builder/changes";
import type { Way } from "@/lib/paths/way";
import { formatList } from "@/utils/stringUtil";
import BlockCard, { type CardActions } from "./BlockCard";
import ConfigText from "./ConfigText";
import Sentence from "./Sentence";
import Setups from "./Setups";

type ChainProps = CardActions & {
  builder: Builder;
  settings: Settings;
  scope: Scope;
  cards: Card[];
  text: BuilderText;
  ways: Way[];
  movement: Movement;
  /** An area that's being moved, and how it would do. */
  moving: { id: string; outcome: Outcome } | null;
  openId: string | null;
  onOpen: (id: string | null) => void;
  onSetup: (setup: Setup) => void;
};

/** Everything that a camera does, from what it looks for to what happens then. */
export default function Chain({
  builder,
  settings,
  scope,
  cards,
  text,
  ways,
  movement,
  moving,
  openId,
  onOpen,
  onSetup,
  ...actions
}: ChainProps) {
  const { t } = useTranslation(["views/builder"]);
  const list = useRef<HTMLDivElement>(null);
  const { config, saved, cameras } = settings;
  const { ruleText, lastDay } = builder;
  const isBare = cards.every(({ origin }) => origin === "shared");
  const [showsSetups, setShowsSetups] = useState<boolean | null>(null);
  const concerned = cameras.filter(
    ({ name }) => scope === null || name === scope,
  );
  const busy = new Set(
    cards
      .filter((card) => {
        const state = builder.getDraft(scope, card)?.state;
        return state && state !== "good";
      })
      .map(({ id }) => id),
  );

  useEffect(() => setShowsSetups(null), [scope]);

  /** Whoever presses a word wants to see its card. */
  const openCard = (id: string) => {
    onOpen(id);
    requestAnimationFrame(() => {
      const card = list.current?.querySelector(
        `[data-card="${CSS.escape(id)}"]`,
      );
      card?.scrollIntoView({ block: "nearest" });
      card?.querySelector("button")?.focus({ preventScroll: true });
    });
  };

  const briefOf = (card: Card): string => {
    switch (card.kind) {
      case "zone": {
        const { count, total } = judgeZone(card.area, ways);
        return total > 0 ? t("brief.zone", { count, total }) : "";
      }
      case "ignore": {
        const { share = 0 } = judgeIgnored(card.area, ways, movement);
        return share > 0
          ? t("brief.ignore", { share: text.percent(share) })
          : "";
      }
      case "record":
        return text.daysText(card.days);
      case "sounds":
        return t("brief.sounds", { count: card.listen.length });
      case "message":
        return formatList(card.rule.channels.map(ruleText.channelText));
      default: {
        const count = countLastDay(lastDay, concerned, card.labels);
        return count > 0 ? t("brief.count", { count }) : "";
      }
    }
  };

  const originOf = (card: Card): string => {
    if (card.kind === "message") {
      return card.origin === "only"
        ? t("origin.only")
        : card.rule.cameras.length === 0
          ? t("origin.shared")
          : t("origin.several");
    }

    if (scope !== null) {
      return card.origin === "own" && !hasShared(card)
        ? t("origin.only")
        : t(`origin.${card.origin}`);
    }

    if (card.onlyOn) {
      return t("origin.onlyOn", {
        cameras: formatList(card.onlyOn.map(ruleText.cameraText)),
      });
    }

    const section = isLook(card.kind)
      ? "objects"
      : card.kind === "sounds"
        ? "sounds"
        : "record";
    const own = cameras.filter(({ name }) => saved.cameras[name]?.[section]);

    return own.length > 0
      ? t("origin.ownSetting", {
          count: own.length,
          cameras: formatList(own.map(({ name }) => ruleText.cameraText(name))),
        })
      : t("origin.everywhere");
  };

  /** Whether other cameras have this block by themselves. */
  const hasShared = (card: Card): boolean => {
    switch (card.kind) {
      case "record":
        return config.record.enabled;
      case "sounds":
        return Boolean(config.sounds?.enabled);
      case "message":
        return card.origin === "shared";
      case "zone":
      case "ignore":
        return false;
      default:
        return card.labels.some((label) =>
          config.objects.track.includes(label),
        );
    }
  };

  const groups = BLOCK_GROUPS.filter(
    ({ key }) => scope !== null || key !== "where",
  );

  return (
    <div ref={list} className="flex min-w-0 flex-col gap-3">
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-sm font-medium text-muted-foreground">
          {scope === null ? t("chain.all") : t("chain.camera")}
        </h3>
        <Button
          size="sm"
          disabled={cards.length === 0 || busy.size > 0}
          onClick={() => cards.forEach(actions.onTest)}
        >
          {t("chain.testAll")}
        </Button>
      </div>
      <Sentence
        cards={builder.getCards(scope, false)}
        busy={busy}
        text={text}
        ruleText={ruleText}
        onOpen={openCard}
      />
      {scope !== null && (
        <Setups
          isOpen={showsSetups ?? isBare}
          onOpenChange={setShowsSetups}
          onChoose={onSetup}
        />
      )}
      {groups.map(({ key, kinds }) => {
        const inGroup = cards
          .filter(({ kind }) => groupOf(kind) === key)
          .sort(
            (a, b) =>
              (kinds as readonly BlockKind[]).indexOf(a.kind) -
              (kinds as readonly BlockKind[]).indexOf(b.kind),
          );

        return (
          <section
            key={key}
            aria-label={t(`group.${key}`)}
            className="flex flex-col gap-1.5"
          >
            <h3 className="mt-1 text-sm font-medium text-muted-foreground">
              {t(`group.${key}`)}
            </h3>
            {inGroup.length > 0 ? (
              inGroup.map((card) => (
                <BlockCard
                  key={keyOf(scope, card)}
                  {...actions}
                  card={card}
                  draft={builder.getDraft(scope, card)}
                  scope={scope}
                  preview={moving?.id === card.id ? moving.outcome : null}
                  isOpen={openId === card.id}
                  brief={briefOf(card)}
                  origin={originOf(card)}
                  isShared={scope !== null && hasShared(card)}
                  known={knownLabels(config)}
                  text={text}
                  ruleText={ruleText}
                  onToggle={() => onOpen(openId === card.id ? null : card.id)}
                />
              ))
            ) : (
              <p className="rounded-lg border border-dashed border-secondary-highlight px-3 py-2.5 text-sm text-muted-foreground">
                {t(`empty.${key}`)}
              </p>
            )}
          </section>
        );
      })}
      <ConfigText
        saved={saved}
        rules={config.messages?.rules ?? []}
        scope={scope}
      />
    </div>
  );
}
