import { Suspense, use, useEffect, useLayoutEffect, useState } from "react";
import {
  LuChevronDown,
  LuChevronLeft,
  LuChevronRight,
  LuExternalLink,
} from "react-icons/lu";
import { Trans, useTranslation } from "react-i18next";
import {
  Link,
  Navigate,
  NavLink,
  useLocation,
  useParams,
} from "react-router-dom";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import GuideContent from "@/components/guides/GuideContent";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import Heading from "@/components/ui/heading";
import { useDocDomain } from "@/hooks/use-doc-domain";
import { useGuides, type Guide } from "@/hooks/use-guides";
import type { GuideHeading } from "@/lib/guides/parse";
import { loadGuide } from "@/lib/guides/sources";
import { cn } from "@/lib/utils";

/** How to use what this version adds to Frigate. */
export default function Guides() {
  const { t } = useTranslation(["views/guides"]);
  const { slug } = useParams();
  const guides = useGuides();
  const guide = guides.find((entry) => entry.slug === slug);

  useEffect(() => {
    document.title = guide
      ? t("documentTitle.guide", { title: guide.title })
      : t("documentTitle.list");
  }, [guide, t]);

  if (slug && !guide) {
    return <Navigate to="/guides" replace />;
  }

  return (
    <div
      // starts at the top again with every guide
      key={slug}
      className="scrollbar-container size-full overflow-y-auto"
    >
      {guide ? (
        <div className="mx-auto flex max-w-screen-xl gap-10 px-4 md:px-6 xl:gap-14">
          <GuideMenu guides={guides} />
          <Suspense
            fallback={<ActivityIndicator className="my-24 min-w-0 flex-1" />}
          >
            <GuideArticle guide={guide} />
          </Suspense>
        </div>
      ) : (
        <GuideList guides={guides} />
      )}
    </div>
  );
}

function GuideList({ guides }: { guides: Guide[] }) {
  const { t } = useTranslation(["views/guides"]);
  const { getLocaleDocUrl } = useDocDomain();

  return (
    <div className="mx-auto max-w-2xl px-4 py-6 md:py-10">
      <Heading as="h3" className="mb-1">
        {t("title")}
      </Heading>
      <p className="text-muted-foreground">{t("description")}</p>
      <ul className="my-6 divide-y divide-secondary overflow-hidden rounded-lg border border-secondary">
        {guides.map(({ slug, title, description, Icon }) => (
          <li key={slug}>
            <Link
              to={`/guides/${slug}`}
              className="flex items-center gap-4 px-4 py-3.5 outline-none transition-colors hover:bg-secondary/60 focus-visible:bg-secondary/60 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
            >
              <Icon
                className="size-5 shrink-0 text-muted-foreground"
                aria-hidden
              />
              <span className="min-w-0 flex-1">
                <span className="block font-medium">{title}</span>
                <span className="block text-sm text-muted-foreground">
                  {description}
                </span>
              </span>
              <LuChevronRight
                className="size-4 shrink-0 text-muted-foreground"
                aria-hidden
              />
            </Link>
          </li>
        ))}
      </ul>
      <p className="text-sm text-muted-foreground">
        <Trans
          ns="views/guides"
          i18nKey="documentation"
          components={{
            docs: (
              <a
                href={getLocaleDocUrl("/")}
                target="_blank"
                rel="noopener noreferrer"
                className="font-medium text-foreground underline decoration-muted-foreground/60 underline-offset-4 hover:decoration-current"
              />
            ),
          }}
        />
        <LuExternalLink className="ml-1 inline size-3" aria-hidden />
      </p>
    </div>
  );
}

/** The other guides, next to the one that is open. */
function GuideMenu({ guides }: { guides: Guide[] }) {
  const { t } = useTranslation(["views/guides"]);

  return (
    <nav
      aria-label={t("title")}
      className="sticky top-0 hidden w-56 shrink-0 flex-col gap-0.5 self-start py-10 lg:flex"
    >
      <Link
        to="/guides"
        className="mb-2 px-3 text-sm font-medium text-muted-foreground hover:text-foreground"
      >
        {t("title")}
      </Link>
      {guides.map(({ slug, title }) => (
        <NavLink
          key={slug}
          to={`/guides/${slug}`}
          className={({ isActive }) =>
            cn(
              "rounded-md px-3 py-1.5 text-sm transition-colors",
              isActive
                ? "bg-secondary font-medium text-foreground"
                : "text-muted-foreground hover:bg-secondary/60 hover:text-foreground",
            )
          }
        >
          {title}
        </NavLink>
      ))}
    </nav>
  );
}

function GuideArticle({ guide }: { guide: Guide }) {
  const { t } = useTranslation(["views/guides"]);
  const { blocks, headings } = use(loadGuide(guide.slug));
  const { hash, key } = useLocation();
  const [isOpen, setIsOpen] = useState(false);

  // the page is there only after it has been loaded, and it scrolls inside of
  // the app, so the browser can't go to the linked place itself
  useLayoutEffect(() => {
    const target = document.getElementById(decodeURIComponent(hash.slice(1)));
    target?.focus({ preventScroll: true });
    // selecting the same link again leads there again
    return target ? keepInView(target) : undefined;
  }, [hash, key]);

  return (
    <>
      <article className="mx-auto min-w-0 max-w-[70ch] flex-1 pb-16 pt-3 lg:pt-10">
        <Link
          to="/guides"
          className="-ml-1 inline-flex min-h-11 items-center gap-1 text-sm text-muted-foreground hover:text-foreground lg:hidden"
        >
          <LuChevronLeft className="size-4" aria-hidden />
          {t("all")}
        </Link>
        <h1 className="mb-4 text-balance text-2xl font-semibold text-foreground md:text-3xl">
          {guide.title}
        </h1>
        <Collapsible
          open={isOpen}
          onOpenChange={setIsOpen}
          className="mb-6 rounded-lg border border-secondary xl:hidden"
        >
          <CollapsibleTrigger className="flex min-h-11 w-full items-center justify-between px-4 text-sm font-medium text-foreground">
            {t("onThisPage")}
            <LuChevronDown
              className={cn(
                "size-4 text-muted-foreground transition-transform",
                isOpen && "rotate-180",
              )}
              aria-hidden
            />
          </CollapsibleTrigger>
          <CollapsibleContent>
            <Headings
              headings={headings}
              className="px-4 pb-3"
              onSelect={() => setIsOpen(false)}
            />
          </CollapsibleContent>
        </Collapsible>
        {/* the text itself is only there in English */}
        <div lang="en" className="leading-7 text-foreground/80">
          <GuideContent page={guide.page} blocks={blocks} />
        </div>
      </article>
      <aside className="sticky top-0 hidden w-56 shrink-0 self-start py-10 xl:block">
        <p className="mb-2 text-sm font-medium text-foreground">
          {t("onThisPage")}
        </p>
        <Headings headings={headings} />
      </aside>
    </>
  );
}

/** What tells that somebody reads something else by now. */
const MOVES = ["wheel", "touchmove", "pointerdown", "keydown"] as const;

/**
 * Scroll to a part of a guide, and again if the text above it takes up more or less space
 * than before, for example once its font has arrived.
 */
function keepInView(target: HTMLElement): () => void {
  const observer = new ResizeObserver(() => target.scrollIntoView());
  const stop = () => {
    observer.disconnect();
    MOVES.forEach((move) => window.removeEventListener(move, stop));
  };

  target.scrollIntoView();
  observer.observe(target.closest("article") ?? target);
  MOVES.forEach((move) =>
    window.addEventListener(move, stop, { passive: true }),
  );
  return stop;
}

type HeadingsProps = {
  headings: GuideHeading[];
  className?: string;
  onSelect?: () => void;
};

function Headings({ headings, className, onSelect }: HeadingsProps) {
  const { t } = useTranslation(["views/guides"]);
  const current = useCurrentHeading(headings);

  return (
    <nav aria-label={t("onThisPage")} className={className}>
      <ul lang="en" className="text-sm">
        {headings
          .filter(({ depth }) => depth <= 3)
          .map(({ id, depth, text }) => (
            <li key={id}>
              <Link
                to={`#${id}`}
                replace
                onClick={onSelect}
                aria-current={id === current || undefined}
                className={cn(
                  "block py-1.5 leading-5 transition-colors hover:text-foreground",
                  depth === 3 && "pl-4",
                  id === current
                    ? "font-medium text-foreground"
                    : "text-muted-foreground",
                )}
              >
                {text}
              </Link>
            </li>
          ))}
      </ul>
    </nav>
  );
}

/** Finds the part of the page that is being read. */
function useCurrentHeading(headings: GuideHeading[]) {
  const { hash, key } = useLocation();
  const [current, setCurrent] = useState<string>();

  useEffect(() => {
    const page = document
      .getElementById(headings[0]?.id)
      ?.closest(".scrollbar-container");
    if (!page) {
      return;
    }

    // where the page is after a link to one of its parts was selected
    const selected = headings.find(({ id }) => `#${id}` === hash)?.id;
    const start = page.scrollTop;

    const update = () => {
      // the last parts can't get to the top, so which one was selected counts
      // until the page is scrolled
      if (selected && Math.abs(page.scrollTop - start) < 1) {
        setCurrent(selected);
        return;
      }

      // reading happens at the top, but the last screen is read to its bottom
      const { top, height } = page.getBoundingClientRect();
      const left = page.scrollHeight - page.clientHeight - page.scrollTop;
      const line = top + 48 + Math.max(0, height - 48 - left);
      const passed = headings.filter(({ id }) => {
        const heading = document.getElementById(id);
        return heading && heading.getBoundingClientRect().top <= line;
      });
      setCurrent(passed.at(-1)?.id);
    };

    update();
    page.addEventListener("scroll", update, { passive: true });
    return () => page.removeEventListener("scroll", update);
  }, [headings, hash, key]);

  return current;
}
