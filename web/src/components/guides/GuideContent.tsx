import {
  createContext,
  isValidElement,
  useContext,
  useMemo,
  type ReactNode,
} from "react";
import type { Element, Root } from "hast";
import type { IconType } from "react-icons";
import {
  LuExternalLink,
  LuInfo,
  LuLightbulb,
  LuOctagonAlert,
  LuTriangleAlert,
} from "react-icons/lu";
import { useTranslation } from "react-i18next";
import ReactMarkdown, { type Components } from "react-markdown";
import { Link } from "react-router-dom";
import remarkGfm from "remark-gfm";
import CopyableCode from "@/components/CopyableCode";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useDocDomain } from "@/hooks/use-doc-domain";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { useUserPersistence } from "@/hooks/use-user-persistence";
import { getGuideUrl } from "@/lib/guides/guides";
import { MENU_NAMESPACES, resolveMenuPath } from "@/lib/guides/menuPath";
import {
  MENU_LINK,
  type CalloutKind,
  type GuideBlock,
} from "@/lib/guides/parse";
import { cn } from "@/lib/utils";

const LINK =
  "font-medium text-foreground underline decoration-muted-foreground/60 underline-offset-4 hover:decoration-current";

/** The page of the documentation that is shown, since its links start there. */
const PageContext = createContext("");

/** Whether changes are explained for the settings pages, or for the config file. */
const MethodContext = createContext<{
  method: string;
  setMethod: (method: string) => void;
}>({ method: "ui", setMethod: () => {} });

type GuideContentProps = { page: string; blocks: GuideBlock[] };

export default function GuideContent({ page, blocks }: GuideContentProps) {
  const [method, setMethod] = useUserPersistence("guides-method", "ui");
  const methodContext = useMemo(
    () => ({ method: method ?? "ui", setMethod }),
    [method, setMethod],
  );

  return (
    <PageContext.Provider value={page}>
      <MethodContext.Provider value={methodContext}>
        <Blocks blocks={blocks} />
      </MethodContext.Provider>
    </PageContext.Provider>
  );
}

function Blocks({ blocks }: { blocks: GuideBlock[] }) {
  return blocks.map((block, i) => {
    switch (block.type) {
      case "text":
        return <Text key={i} text={block.text} />;
      case "heading":
        return <GuideHeading key={i} {...block} />;
      case "callout":
        return <Callout key={i} {...block} />;
      case "tabs":
        return <MethodTabs key={i} tabs={block.tabs} />;
    }
  });
}

type GuideHeadingProps = { id: string; depth: number; text: string };

function GuideHeading({ id, depth, text }: GuideHeadingProps) {
  const Tag = depth === 2 ? "h2" : depth === 3 ? "h3" : "h4";

  return (
    <Tag
      id={id}
      // links to this place move the focus here
      tabIndex={-1}
      className={cn(
        "scroll-mt-6 text-balance font-semibold text-foreground outline-none",
        depth === 2 && "mb-3 mt-12 text-xl",
        depth === 3 && "mb-2 mt-8 text-lg",
        depth > 3 && "mb-2 mt-6 text-base",
      )}
    >
      {text}
    </Tag>
  );
}

const CALLOUT_ICONS: Record<CalloutKind, IconType> = {
  note: LuInfo,
  tip: LuLightbulb,
  info: LuInfo,
  warning: LuTriangleAlert,
  danger: LuOctagonAlert,
};

type CalloutProps = { kind: CalloutKind; title: string; blocks: GuideBlock[] };

function Callout({ kind, title, blocks }: CalloutProps) {
  const { t } = useTranslation(["views/guides"]);
  const Icon = CALLOUT_ICONS[kind];
  const isWarning = kind === "warning" || kind === "danger";

  const getName = () => {
    switch (kind) {
      case "tip":
        return t("callout.tip");
      case "warning":
        return t("callout.warning");
      case "danger":
        return t("callout.danger");
      default:
        return t("callout.note");
    }
  };

  return (
    <div
      role="note"
      className={cn(
        "my-5 rounded-lg border px-4 py-3",
        isWarning
          ? "border-amber-500/50 bg-amber-50 dark:border-amber-500/30 dark:bg-amber-950/20"
          : "border-secondary bg-secondary/50",
      )}
    >
      <p
        className={cn(
          "flex items-center gap-2 font-medium",
          isWarning && "text-amber-800 dark:text-amber-400",
        )}
      >
        <Icon className="size-4 shrink-0" aria-hidden />
        {title || getName()}
      </p>
      <Blocks blocks={blocks} />
    </div>
  );
}

function MethodTabs({
  tabs,
}: {
  tabs: { value: string; blocks: GuideBlock[] }[];
}) {
  const { t } = useTranslation(["views/guides"]);
  const { method, setMethod } = useContext(MethodContext);
  const value = tabs.some((tab) => tab.value === method)
    ? method
    : tabs[0]?.value;

  return (
    <Tabs value={value} onValueChange={setMethod} className="my-5">
      <TabsList className="h-9">
        {tabs.map((tab) => (
          <TabsTrigger key={tab.value} value={tab.value} className="py-1">
            {tab.value === "ui" ? t("method.ui") : t("method.yaml")}
          </TabsTrigger>
        ))}
      </TabsList>
      {tabs.map((tab) => (
        <TabsContent key={tab.value} value={tab.value} className="mt-4">
          <Blocks blocks={tab.blocks} />
        </TabsContent>
      ))}
    </Tabs>
  );
}

function getText(node: Root | Element): string {
  return node.children
    .map((child) =>
      child.type === "text"
        ? child.value
        : child.type === "element"
          ? getText(child)
          : "",
    )
    .join("");
}

/**
 * Phones have no room for more than two columns, so there, the cells of a row
 * are shown below each other. Then every cell has to say what it is about.
 */
function labelCells() {
  const getAll = (node: Root | Element, tag: string): Element[] =>
    node.children.flatMap((child) =>
      child.type !== "element"
        ? []
        : child.tagName === tag
          ? [child]
          : getAll(child, tag),
    );

  return (tree: Root) => {
    for (const table of getAll(tree, "table")) {
      const labels = getAll(table, "th").map(getText);
      if (labels.length < 3) {
        continue;
      }
      for (const row of getAll(table, "tr")) {
        getAll(row, "td").forEach((cell, i) => {
          if (i > 0) {
            cell.properties.dataLabel = labels[i];
          }
        });
      }
    }
  };
}

function Text({ text }: { text: string }) {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      rehypePlugins={[labelCells]}
      // the text is our own documentation, and has links to menus
      urlTransform={(url) => url}
      components={COMPONENTS}
    >
      {text}
    </ReactMarkdown>
  );
}

const COMPONENTS: Components = {
  p: ({ node: _n, ...props }) => <p className="my-3" {...props} />,
  ul: ({ node: _n, ...props }) => (
    <ul
      className="my-3 list-disc space-y-2 pl-5 marker:text-muted-foreground"
      {...props}
    />
  ),
  ol: ({ node: _n, ...props }) => (
    <ol
      className="my-3 list-decimal space-y-2 pl-5 marker:text-muted-foreground"
      {...props}
    />
  ),
  strong: ({ node: _n, ...props }) => (
    <strong className="font-semibold text-foreground" {...props} />
  ),
  code: ({ node: _n, ...props }) => (
    <code
      className="rounded bg-secondary px-1 py-0.5 font-mono text-[0.875em] [overflow-wrap:anywhere]"
      {...props}
    />
  ),
  pre: ({ children }) => {
    const code = isValidElement<{ children?: ReactNode }>(children)
      ? children.props.children
      : children;
    return (
      <CopyableCode
        className="my-4"
        code={String(code ?? "").replace(/\n$/, "")}
      />
    );
  },
  a: ({ href = "", children }) => <GuideLink href={href}>{children}</GuideLink>,
  table: ({ node: _n, ...props }) => (
    <div className="my-5 overflow-x-auto rounded-lg border border-secondary">
      <table
        role="table"
        className="w-full text-sm leading-6 max-sm:block"
        {...props}
      />
    </div>
  ),
  thead: ({ node: _n, ...props }) => (
    <thead className="bg-secondary/50 max-sm:hidden" {...props} />
  ),
  tbody: ({ node: _n, ...props }) => (
    <tbody
      role="rowgroup"
      className="divide-y divide-secondary max-sm:block sm:border-t sm:border-secondary"
      {...props}
    />
  ),
  tr: ({ node: _n, ...props }) => (
    <tr role="row" className="max-sm:block max-sm:p-3" {...props} />
  ),
  th: ({ node: _n, ...props }) => (
    <th
      role="columnheader"
      className="px-3 py-2 text-left font-medium text-foreground"
      {...props}
    />
  ),
  td: ({ node: _n, ...props }) => (
    <td
      role="cell"
      className="align-top first:text-foreground max-sm:block max-sm:pt-2 max-sm:first:pt-0 max-sm:first:font-medium max-sm:data-[label]:before:block max-sm:data-[label]:before:text-xs max-sm:data-[label]:before:text-muted-foreground max-sm:data-[label]:before:content-[attr(data-label)] sm:px-3 sm:py-2.5"
      {...props}
    />
  ),
};

type GuideLinkProps = { href: string; children: ReactNode };

function GuideLink({ href, children }: GuideLinkProps) {
  const page = useContext(PageContext);
  const { getLocaleDocUrl } = useDocDomain();

  if (href.startsWith(MENU_LINK)) {
    return <MenuPath path={decodeURIComponent(href.slice(MENU_LINK.length))} />;
  }

  const isWebsite = /^[a-z]+:/.test(href);
  // other pages of the documentation are linked by their files
  const target = new URL(
    href.replace(/\.md(?=#|$)/, ""),
    `https://docs/${page}`,
  );
  const path = target.pathname + target.hash;
  if (href.startsWith("#") || (!isWebsite && getGuideUrl(path))) {
    return (
      <Link
        to={href.startsWith("#") ? href : getLocaleDocUrl(path)}
        className={LINK}
      >
        {children}
      </Link>
    );
  }

  return (
    <a
      href={isWebsite ? href : getLocaleDocUrl(path)}
      target="_blank"
      rel="noopener noreferrer"
      className={LINK}
    >
      {children}
      <LuExternalLink className="ml-1 inline size-[0.8em]" aria-hidden />
    </a>
  );
}

/** The way to a page through the menus, which leads right there when selected. */
function MenuPath({ path }: { path: string }) {
  const { t, i18n } = useTranslation(MENU_NAMESPACES);
  const isAdmin = useIsAdmin();
  const { names, url } = useMemo(
    () => resolveMenuPath(path, { t, en: i18n.getFixedT("en"), isAdmin }),
    [path, t, i18n, isAdmin],
  );

  // lines only break behind an arrow
  const way = names.join("\u00a0› ");

  return url ? (
    <Link to={url} className={LINK} data-menu-path={path}>
      {way}
    </Link>
  ) : (
    <span className="font-medium text-foreground" data-menu-path={path}>
      {way}
    </span>
  );
}
