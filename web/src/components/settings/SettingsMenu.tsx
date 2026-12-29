import { useMemo, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { IconType } from "react-icons";
import {
  LuBellRing,
  LuCctv,
  LuChevronRight,
  LuHardDrive,
  LuScanSearch,
  LuSearch,
  LuSlidersHorizontal,
  LuUsers,
  LuWrench,
  LuX,
} from "react-icons/lu";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { Input } from "@/components/ui/input";
import type { SettingsTarget } from "@/lib/settings/merged";
import { buildIndex, searchSettings } from "@/lib/settings/search";
import {
  getPlace,
  getVisibleTopics,
  viewsOf,
  type SettingsPage,
  type TopicKey,
} from "@/lib/settings/topics";
import { cn } from "@/lib/utils";
import type { SettingsType } from "@/types/settings";

const TOPIC_ICONS: Record<TopicKey, IconType> = {
  cameras: LuCctv,
  detection: LuScanSearch,
  recording: LuHardDrive,
  alerts: LuBellRing,
  people: LuUsers,
  system: LuSlidersHorizontal,
  advanced: LuWrench,
};

const FOCUS =
  "outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-selected";
const ROW = cn(
  "flex w-full items-center gap-2 rounded-md px-3 text-left text-sm transition-colors duration-150 [@media(hover:hover)]:hover:bg-secondary",
  FOCUS,
);

/** Topics that open above the current page would push it off the screen. */
function showRow(row: HTMLElement | null) {
  row?.scrollIntoView({ block: "nearest" });
}

type SettingsMenuProps = {
  /** The view that is open next to the menu, if both are on screen. */
  current?: SettingsType;
  /** Larger rows, and a line that says what each topic is for. */
  isTouch?: boolean;
  isVisible: (view: SettingsType) => boolean;
  /** Whether the server's processor can't run this. */
  cantRun: (view: SettingsType) => boolean;
  /** Marks for unsaved changes, and for cameras with their own settings. */
  renderMarks: (views: SettingsType[]) => ReactNode;
  onOpen: (target: SettingsTarget) => void;
};

/** The settings by topic, with a search that understands plain words. */
export default function SettingsMenu({
  current,
  isTouch = false,
  isVisible,
  cantRun,
  renderMarks,
  onOpen,
}: SettingsMenuProps) {
  const { t } = useTranslation(["views/settings"]);
  const [query, setQuery] = useState("");
  const resultsRef = useRef<HTMLUListElement>(null);

  const topics = useMemo(() => getVisibleTopics(isVisible), [isVisible]);
  const index = useMemo(() => buildIndex(topics, t), [topics, t]);
  const hits = useMemo(
    () => searchSettings(index, query, t("find.ignored")),
    [index, query, t],
  );

  const place = current && getPlace(current);
  const [openTopics, setOpenTopics] = useState<ReadonlySet<TopicKey>>(
    () => new Set(),
  );
  // the topic of the page on screen opens by itself, but may be closed again
  const [shownTopic, setShownTopic] = useState<TopicKey>();
  if (place && place.topic !== shownTopic) {
    setShownTopic(place.topic);
    setOpenTopics(new Set([...openTopics, place.topic]));
  }

  const toggle = (topic: TopicKey) => {
    const next = new Set(openTopics);
    if (!next.delete(topic)) {
      next.add(topic);
    }
    setOpenTopics(next);
  };

  const open = (target: SettingsTarget) => {
    setQuery("");
    onOpen(target);
  };

  const renderPage = (page: SettingsPage) => {
    const views = page.parts.flatMap(viewsOf);
    const isCurrent = page.key === place?.page.key;
    const isImpossible = views.every(cantRun);

    return (
      <li key={page.key}>
        <button
          ref={isCurrent ? showRow : undefined}
          type="button"
          className={cn(
            ROW,
            isTouch ? "min-h-11 py-2" : "min-h-8 py-1.5",
            "pl-9",
            isCurrent
              ? "bg-secondary font-medium text-primary"
              : "text-primary-variant",
            isImpossible && "text-muted-foreground",
          )}
          aria-current={isCurrent ? "page" : undefined}
          onClick={() => open({ view: views[0] })}
        >
          <span className="min-w-0 flex-1 break-words">
            {t(`pages.${page.key}.title`)}
            {isImpossible && (
              <span className="block text-xs font-normal">
                {t("needsAvx.short")}
              </span>
            )}
          </span>
          {renderMarks(views)}
        </button>
      </li>
    );
  };

  // a handful of pages needs no search
  const hasSearch = index.length > 5;
  const isSearching = query.trim() !== "";

  return (
    <nav
      aria-label={t("menu.settings", { ns: "common" })}
      className="flex flex-col gap-2"
    >
      {hasSearch && (
        <div role="search" className="relative">
          <LuSearch
            aria-hidden
            className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
          />
          <Input
            className={cn(
              "text-md w-full px-9 md:text-sm",
              isTouch ? "h-11" : "h-9",
            )}
            aria-label={t("find.label")}
            placeholder={t("find.placeholder")}
            autoComplete="off"
            enterKeyHint="go"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                setQuery("");
              } else if (e.key === "Enter" && hits.length > 0) {
                open(hits[0]);
              } else if (e.key === "ArrowDown") {
                e.preventDefault();
                resultsRef.current?.querySelector("button")?.focus();
              }
            }}
          />
          {query && (
            <button
              type="button"
              aria-label={t("find.clear")}
              className={cn(
                "absolute right-0 top-0 flex h-full w-9 items-center justify-center rounded-md text-muted-foreground hover:text-primary",
                FOCUS,
              )}
              onClick={() => setQuery("")}
            >
              <LuX className="size-4" />
            </button>
          )}
        </div>
      )}

      {isSearching ? (
        <>
          <p
            role="status"
            className={
              hits.length > 0
                ? "sr-only"
                : "px-3 py-2 text-sm text-muted-foreground"
            }
          >
            {hits.length > 0
              ? `${t("find.results")}: ${hits.length}`
              : t("find.none")}
          </p>
          <ul ref={resultsRef} aria-label={t("find.results")}>
            {hits.map(({ view, section, title, detail }) => (
              <li key={view}>
                <button
                  type="button"
                  className={cn(ROW, "min-h-11 py-2")}
                  onClick={() => open({ view, section })}
                >
                  <span className="min-w-0 break-words">
                    <span className="block font-medium text-primary">
                      {title}
                    </span>
                    <span className="block text-xs text-muted-foreground">
                      {cantRun(view) ? t("needsAvx.short") : detail}
                    </span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </>
      ) : (
        topics.map(({ key, pages }) => {
          const Icon = TOPIC_ICONS[key];
          const isOpen = openTopics.has(key);

          return (
            <Collapsible
              key={key}
              open={isOpen}
              onOpenChange={() => toggle(key)}
            >
              <CollapsibleTrigger
                className={cn(
                  ROW,
                  isTouch ? "min-h-14 py-2" : "min-h-9 py-1.5",
                )}
              >
                <Icon
                  aria-hidden
                  className={cn(
                    "size-4 shrink-0",
                    key === place?.topic
                      ? "text-selected"
                      : "text-muted-foreground",
                  )}
                />
                <span className="min-w-0 flex-1">
                  <span className="block font-medium text-primary">
                    {t(`topics.${key}.title`)}
                  </span>
                  {isTouch && (
                    <span className="block text-xs text-muted-foreground">
                      {t(`topics.${key}.description`)}
                    </span>
                  )}
                </span>
                {!isOpen &&
                  renderMarks(
                    pages.flatMap(({ parts }) => parts.flatMap(viewsOf)),
                  )}
                <LuChevronRight
                  aria-hidden
                  className={cn(
                    "size-4 shrink-0 text-muted-foreground transition-transform duration-200 motion-reduce:transition-none",
                    isOpen && "rotate-90",
                  )}
                />
              </CollapsibleTrigger>
              <CollapsibleContent>
                <ul className="pb-1">{pages.map(renderPage)}</ul>
              </CollapsibleContent>
            </Collapsible>
          );
        })
      )}
    </nav>
  );
}
