import { Fragment, type ReactElement, type ReactNode } from "react";
import { Trans, useTranslation } from "react-i18next";
import type { BuilderText } from "@/hooks/use-builder-text";
import type { RuleText } from "@/hooks/use-rule-text";
import { LOOKS } from "@/lib/builder/blocks";
import type { AreaCard, Card } from "@/lib/builder/cards";
import { cn } from "@/lib/utils";
import { formatList } from "@/utils/stringUtil";

type SentenceProps = {
  cards: Card[];
  /** The ones that aren't sure yet. */
  busy: ReadonlySet<string>;
  text: BuilderText;
  ruleText: RuleText;
  onOpen: (id: string) => void;
};

/** What a camera does, in plain words. Each blue one opens its block. */
export default function Sentence({
  cards,
  busy,
  text,
  ruleText,
  onOpen,
}: SentenceProps) {
  const { t, i18n } = useTranslation(["views/builder"]);
  const find = (kind: Card["kind"]) => cards.find((card) => card.kind === kind);

  const word = ({ id }: Card, children: string) => (
    <button
      type="button"
      onClick={() => onOpen(id)}
      className={cn(
        "rounded-sm font-semibold text-selected underline decoration-1 underline-offset-4 hover:decoration-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-selected",
        busy.has(id) && "decoration-dotted decoration-2",
      )}
    >
      {children}
    </button>
  );

  const looks = LOOKS.flatMap((kind) => find(kind) ?? []);
  const sounds = find("sounds");
  const record = find("record");
  const messages = cards.filter((card) => card.kind === "message");
  // what can be seen comes first here as well
  const message =
    messages.find(({ rule }) => rule.sounds.length === 0) ?? messages[0];
  const zone = cards.find(
    (card): card is AreaCard => card.kind === "zone" && card.isRequired,
  );
  const ignored = cards.filter(({ kind }) => kind === "ignore");

  const what = (
    <WordList
      language={i18n.language}
      words={looks.map((card) =>
        word(card, t(`sentence.word.${card.kind as (typeof LOOKS)[number]}`)),
      )}
    />
  );
  const soundWord = sounds ? word(sounds, t("sentence.word.sounds")) : <></>;
  const sentences: ReactNode[] = [];
  const say = (
    key: string,
    components: Record<string, ReactElement> = {},
    count?: number,
  ) =>
    sentences.push(
      <Trans
        key={key}
        ns="views/builder"
        i18nKey={`sentence.${key}`}
        components={components}
        count={count}
      />,
    );

  if (looks.length > 0) {
    if (sounds) {
      say("looksAndListens", { what, sounds: soundWord });
    } else {
      say("looks", { what });
    }
  } else if (sounds) {
    say("listens", { sounds: soundWord });
  } else {
    say("nothing");
  }

  if (message) {
    const channels = word(
      message,
      formatList(message.rule.channels.map(ruleText.channelText)),
    );

    if (message.rule.sounds.length > 0) {
      say("messageSounds", { message: channels });
    } else if (zone && message.rule.zones.includes(zone.name)) {
      say("messageZone", {
        zone: word(zone, t("sentence.word.zone")),
        message: channels,
      });
    } else {
      say("message", { message: channels });
    }
  } else if (zone && looks.length > 0) {
    say("zone", { zone: word(zone, t("sentence.word.zone")) });
  }

  if (ignored.length > 0) {
    say(
      "ignore",
      {
        ignore: word(
          ignored[0],
          t("sentence.word.ignore", { count: ignored.length }),
        ),
      },
      ignored.length,
    );
  }

  if (record?.kind !== "record") {
    say("noRecord");
  } else if (record.days > 0) {
    say("record", { record: word(record, text.daysText(record.days)) });
  } else {
    say("clips", { record: word(record, t("sentence.word.clips")) });
  }

  return (
    <p className="text-pretty text-lg font-medium leading-relaxed">
      {sentences.map((sentence, i) => (
        <Fragment key={i}>
          {i > 0 && " "}
          {sentence}
        </Fragment>
      ))}
    </p>
  );
}

/** "one, two and three", the way the language does it. */
function WordList({
  words,
  language,
}: {
  words: ReactNode[];
  language: string;
}) {
  const parts = new Intl.ListFormat(language).formatToParts(
    words.map((_, i) => String(i)),
  );

  return (
    <>
      {parts.map(({ type, value }, i) => (
        <Fragment key={i}>
          {type === "element" ? words[Number(value)] : value}
        </Fragment>
      ))}
    </>
  );
}
