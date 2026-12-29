import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuCheck, LuChevronDown, LuTriangleAlert } from "react-icons/lu";
import { Link } from "react-router-dom";
import ToggleChips from "@/components/input/ToggleChips";
import ChannelChips from "@/components/messages/ChannelChips";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Slider } from "@/components/ui/slider";
import type { Draft } from "@/hooks/use-builder";
import type { BuilderText } from "@/hooks/use-builder-text";
import type { RuleText } from "@/hooks/use-rule-text";
import { isLook, labelOptions, SOUNDS } from "@/lib/builder/blocks";
import type { Card, Scope } from "@/lib/builder/cards";
import type { Fix, Outcome } from "@/lib/builder/trials";
import { cn } from "@/lib/utils";
import { getTranslatedLabel } from "@/utils/i18n";
import BlockIcon from "./BlockIcon";

const MAX_DAYS = 60;

const PAGES = {
  whoDetects: "/settings?page=systemBrowserDetection",
  messages: "/settings?page=messages",
};

export type CardActions = {
  onChange: (card: Card) => void;
  onTest: (card: Card) => void;
  onAnswer: (card: Card, hasArrived: boolean) => void;
  onSaveAnyway: (card: Card) => void;
  onDiscard: (card: Card) => void;
  onFix: (card: Card, fix: Fix) => void;
  onRemove: (card: Card) => void;
  onShare: (card: Card) => void;
};

type BlockCardProps = CardActions & {
  card: Card;
  draft?: Draft;
  scope: Scope;
  /** How an area that's being moved would do. */
  preview: Outcome | null;
  isOpen: boolean;
  /** A few words for a closed card. */
  brief: string;
  /** Whose setting it is. */
  origin: string;
  /** Whether all cameras have it, so it can be off just for this one. */
  isShared: boolean;
  known: string[];
  text: BuilderText;
  ruleText: RuleText;
  onToggle: () => void;
};

/** A block that's in place: how its test goes, and what can be set about it. */
export default function BlockCard({
  card,
  draft,
  scope,
  preview,
  isOpen,
  brief,
  origin,
  isShared,
  known,
  text,
  ruleText,
  onToggle,
  onChange,
  onTest,
  onAnswer,
  onSaveAnyway,
  onDiscard,
  onFix,
  onRemove,
  onShare,
}: BlockCardProps) {
  const { t } = useTranslation(["views/builder"]);
  const bodyId = useId();
  const state = draft?.state;
  const isRunning = state === "building" || state === "testing";
  // whoever has to do something shouldn't have to look for it
  const isBusy = !!state && state !== "good";
  const isBad = state === "bad" || preview?.state === "bad";
  const outcome = preview ?? draft?.outcome;
  const days = card.kind === "record" ? card.days : 0;
  const isElsewhere = card.kind === "message" && isShared && scope !== null;
  const fix = state === "bad" ? draft?.outcome?.fix : undefined;

  const status = isRunning
    ? draft?.step
      ? t(`step.${draft.step}`)
      : ""
    : outcome
      ? text.findingText(card, outcome.finding, scope, days)
      : "";

  return (
    <div
      data-card={card.id}
      className={cn(
        "scroll-mb-24 rounded-lg border bg-secondary/40 transition-colors",
        isBad
          ? "border-red-500"
          : isBusy
            ? "border-selected"
            : "border-secondary-highlight",
      )}
    >
      <h4>
        <button
          type="button"
          aria-expanded={isOpen}
          aria-controls={bodyId}
          onClick={onToggle}
          className="flex min-h-12 w-full items-center gap-2.5 rounded-lg px-3 text-left text-sm font-semibold hover:bg-secondary/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-selected"
        >
          <BlockIcon kind={card.kind} />
          <span className="min-w-0 flex-1 truncate">{text.cardText(card)}</span>
          {state ? (
            <StateText state={state} isSaved={draft.isSaved} />
          ) : (
            <span className="shrink-0 font-normal tabular-nums text-muted-foreground">
              {brief}
            </span>
          )}
          <LuChevronDown
            aria-hidden
            className={cn(
              "size-4 shrink-0 text-muted-foreground transition-transform duration-200",
              isOpen && "rotate-180",
            )}
          />
        </button>
      </h4>
      {isOpen && (
        <div id={bodyId} className="flex flex-col gap-3 px-3 pb-3">
          {draft && isBusy && <Steps draft={draft} />}
          <div role="status" className="text-pretty text-sm empty:hidden">
            {status && (
              <p
                className={cn(
                  preview && isBad && "text-red-700 dark:text-red-400",
                )}
              >
                {status}
                {isRunning && draft?.detail && (
                  <span className="tabular-nums"> {draft.detail}</span>
                )}
              </p>
            )}
          </div>

          {state === "ask" && (
            <div className="flex flex-wrap gap-2">
              <Button
                size="sm"
                variant="select"
                onClick={() => onAnswer(card, true)}
              >
                {t("action.arrived")}
              </Button>
              <Button size="sm" onClick={() => onAnswer(card, false)}>
                {t("action.notArrived")}
              </Button>
            </div>
          )}
          {state === "bad" && draft && (
            <div className="flex flex-wrap gap-2">
              {fix?.kind === "page" ? (
                <Button size="sm" variant="select" asChild>
                  <Link to={PAGES[fix.page]}>{text.fixText(card, fix)}</Link>
                </Button>
              ) : (
                fix && (
                  <Button
                    size="sm"
                    variant="select"
                    onClick={() => onFix(card, fix)}
                  >
                    {text.fixText(card, fix)}
                  </Button>
                )
              )}
              {!draft.isSaved && (
                <>
                  {draft.outcome?.canSave && (
                    <Button size="sm" onClick={() => onSaveAnyway(card)}>
                      {t("action.saveAnyway")}
                    </Button>
                  )}
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => onDiscard(card)}
                  >
                    {t("action.discard")}
                  </Button>
                </>
              )}
            </div>
          )}

          {!isElsewhere && (
            <Fields
              card={card}
              known={known}
              text={text}
              ruleText={ruleText}
              onChange={onChange}
            />
          )}

          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
            {isRunning ? (
              <LinkButton
                text={t("action.cancel")}
                onClick={() => onDiscard(card)}
              />
            ) : (
              <LinkButton
                text={t("action.test")}
                onClick={() => onTest(card)}
              />
            )}
            {card.kind === "message" && card.rule.name && (
              <Link
                to={PAGES.messages}
                className="inline-flex min-h-8 items-center font-medium text-selected hover:underline"
              >
                {t("action.editRule")}
              </Link>
            )}
            {scope === null && card.onlyOn && !isBusy && (
              <LinkButton
                text={t("action.everywhere")}
                onClick={() => onChange({ ...card, onlyOn: undefined })}
              />
            )}
            {card.origin === "own" && isShared && !isBusy && (
              <LinkButton
                text={t("action.share")}
                onClick={() => onShare(card)}
              />
            )}
            {!isElsewhere && (!draft || draft.isSaved) && (
              <LinkButton
                text={
                  scope !== null && isShared
                    ? t("action.off")
                    : t("action.remove")
                }
                onClick={() => onRemove(card)}
              />
            )}
          </div>
          <p className="text-xs text-muted-foreground">{origin}</p>
        </div>
      )}
    </div>
  );
}

function LinkButton({ text, onClick }: { text: string; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="min-h-8 rounded-sm font-medium text-selected hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-selected"
    >
      {text}
    </button>
  );
}

function StateText({
  state,
  isSaved,
}: {
  state: Draft["state"];
  isSaved: boolean;
}) {
  const { t } = useTranslation(["views/builder"]);

  return (
    <span
      className={cn(
        "flex shrink-0 items-center gap-1",
        state === "good"
          ? "text-green-700 dark:text-green-400"
          : state === "bad"
            ? "text-red-700 dark:text-red-400"
            : "text-selected",
      )}
    >
      {state === "good" && <LuCheck aria-hidden className="size-4" />}
      {state === "bad" && <LuTriangleAlert aria-hidden className="size-4" />}
      {t(`state.${state === "bad" && isSaved ? "failed" : state}`)}
    </span>
  );
}

/** Building, testing, working: where it is, and how far. */
function Steps({ draft: { state, share, isSaved } }: { draft: Draft }) {
  const { t } = useTranslation(["views/builder"]);
  const current = state === "building" ? 0 : 1;
  const steps = (["building", "testing", "good"] as const).slice(
    // nothing is built if it's only tested again
    isSaved ? 1 : 0,
  );

  return (
    <ol className="flex gap-1.5">
      {steps.map((step) => {
        const place = ["building", "testing", "good"].indexOf(step);
        const isDone = place < current;
        const isNow = place === current;
        const isBad = isNow && state === "bad";

        return (
          <li
            key={step}
            aria-current={isNow ? "step" : undefined}
            className={cn(
              "flex min-w-0 flex-1 flex-col gap-1 text-xs",
              isBad
                ? "font-medium text-red-700 dark:text-red-400"
                : isNow
                  ? "font-medium"
                  : "text-muted-foreground",
            )}
          >
            <span className="h-1 overflow-hidden rounded-full bg-secondary-highlight">
              <span
                className={cn(
                  "block h-full rounded-full transition-[width] duration-300",
                  isBad
                    ? "bg-red-500"
                    : isDone
                      ? "bg-green-500"
                      : "bg-selected",
                )}
                style={{
                  width:
                    isDone || isBad
                      ? "100%"
                      : isNow
                        ? barWidth(state, share)
                        : 0,
                }}
              />
            </span>
            {t(`state.${step}`)}
          </li>
        );
      })}
    </ol>
  );
}

function barWidth(state: Draft["state"], share: number): string {
  return state === "building"
    ? "60%"
    : state === "ask"
      ? "100%"
      : `${Math.max(6, share * 100)}%`;
}

type FieldsProps = {
  card: Card;
  known: string[];
  text: BuilderText;
  ruleText: RuleText;
  onChange: (card: Card) => void;
};

/** What can be set about a block. Everything else has its own page. */
function Fields({ card, known, text, ruleText, onChange }: FieldsProps) {
  const { t } = useTranslation(["views/builder"]);
  const id = useId();

  switch (card.kind) {
    case "zone":
    case "ignore":
      return (
        <div className="flex flex-col gap-3">
          <div className="flex items-center gap-3 text-sm">
            <label htmlFor={`${id}-name`} className="shrink-0">
              {t("field.name")}
            </label>
            <NameInput
              id={`${id}-name`}
              value={card.title}
              onChange={(title) => onChange({ ...card, title })}
            />
          </div>
          {card.kind === "zone" && (
            <label className="flex min-h-8 cursor-pointer items-center gap-2.5 text-sm">
              <Checkbox
                className="size-5 shrink-0 data-[state=checked]:border-selected data-[state=checked]:bg-selected data-[state=checked]:text-selected-foreground"
                checked={card.isRequired}
                onCheckedChange={(isChecked) =>
                  onChange({ ...card, isRequired: isChecked === true })
                }
              />
              {t("field.onlyHere")}
            </label>
          )}
        </div>
      );
    case "record":
      return (
        <DaysSlider
          days={card.days}
          text={text}
          onChange={(days) => onChange({ ...card, days })}
        />
      );
    case "sounds":
      return (
        <ToggleChips
          label={t("field.sounds")}
          options={[...new Set([...SOUNDS, ...card.listen])].map((sound) => ({
            value: sound,
            text: getTranslatedLabel(sound, "audio"),
          }))}
          chosen={card.listen}
          onChange={(listen) =>
            listen.length > 0 && onChange({ ...card, listen })
          }
        />
      );
    case "message":
      return (
        <ChannelChips
          label={t("field.channels")}
          chosen={card.rule.channels}
          onChange={(channels) =>
            channels.length > 0 &&
            onChange({ ...card, rule: { ...card.rule, channels } })
          }
          text={ruleText}
        />
      );
    default: {
      const options = isLook(card.kind)
        ? labelOptions(card.kind, known, card.labels)
        : [];

      return options.length > 1 ? (
        <ToggleChips
          label={t("field.labels")}
          options={options.map((label) => ({
            value: label,
            text: getTranslatedLabel(label),
          }))}
          chosen={card.labels}
          onChange={(labels) =>
            labels.length > 0 && onChange({ ...card, labels })
          }
        />
      ) : null;
    }
  }
}

type NameInputProps = {
  id: string;
  value: string;
  onChange: (value: string) => void;
};

/** Takes a name when somebody is done with it. */
function NameInput({ id, value, onChange }: NameInputProps) {
  const [name, setName] = useState(value);

  useEffect(() => setName(value), [value]);

  const finish = () => {
    const next = name.trim();

    if (!next) {
      setName(value);
    } else if (next !== value) {
      onChange(next);
    }
  };

  return (
    <Input
      id={id}
      className="text-md h-9 min-w-0 flex-1 md:text-sm"
      maxLength={40}
      value={name}
      onChange={({ target }) => setName(target.value)}
      onBlur={finish}
      onKeyDown={({ key, currentTarget }) =>
        key === "Enter" && currentTarget.blur()
      }
    />
  );
}

type DaysSliderProps = {
  days: number;
  text: BuilderText;
  onChange: (days: number) => void;
};

function DaysSlider({ days, text, onChange }: DaysSliderProps) {
  const { t } = useTranslation(["views/builder"]);
  const [value, setValue] = useState(days);

  useEffect(() => setValue(days), [days]);

  return (
    <div className="flex flex-col gap-1 text-sm">
      <div className="flex justify-between gap-3">
        <span>{t("field.days")}</span>
        <span className="font-semibold tabular-nums">
          {text.daysText(value)}
        </span>
      </div>
      <Slider
        className="h-8"
        min={0}
        max={Math.max(MAX_DAYS, days)}
        step={1}
        value={[value]}
        thumbLabel={t("field.days")}
        thumbValueText={text.daysText(value)}
        onValueChange={([next]) => setValue(next)}
        onValueCommit={([next]) => next !== days && onChange(next)}
      />
    </div>
  );
}
