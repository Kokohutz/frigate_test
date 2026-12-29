import { useMemo } from "react";
import { dump } from "js-yaml";
import { useTranslation } from "react-i18next";
import { LuChevronDown } from "react-icons/lu";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import type { SavedSettings, Scope } from "@/lib/builder/cards";
import { shorten } from "@/lib/messages/rules";
import type { MessageRule } from "@/types/messages";

type ConfigTextProps = {
  saved: SavedSettings;
  rules: MessageRule[];
  scope: Scope;
};

/** What the blocks have become in the config file, with the names from there. */
export default function ConfigText({ saved, rules, scope }: ConfigTextProps) {
  const { t } = useTranslation(["views/builder"]);
  const text = useMemo(() => {
    const own = scope === null ? null : saved.cameras[scope];
    const concerned = rules
      .filter(({ cameras }) =>
        scope === null ? cameras.length === 0 : cameras.includes(scope),
      )
      .map(shorten);
    const content = {
      ...(scope === null ? saved.shared : {}),
      ...(own && Object.keys(own).length > 0
        ? { cameras: { [scope!]: own } }
        : {}),
      ...(concerned.length > 0 ? { messages: { rules: concerned } } : {}),
    };

    return Object.keys(content).length > 0 ? dump(content) : null;
  }, [rules, saved, scope]);

  return (
    <Collapsible>
      <CollapsibleTrigger className="group flex min-h-11 w-full items-center gap-2 rounded-sm text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-selected">
        <LuChevronDown
          aria-hidden
          className="size-4 shrink-0 text-muted-foreground transition-transform duration-200 group-data-[state=open]:rotate-180"
        />
        {t("config.title")}
      </CollapsibleTrigger>
      <CollapsibleContent>
        {text ? (
          <pre
            tabIndex={0}
            className="scrollbar-container max-h-80 overflow-auto rounded-lg bg-secondary p-3 text-xs leading-relaxed"
          >
            {text}
          </pre>
        ) : (
          <p className="text-sm text-muted-foreground">{t("config.nothing")}</p>
        )}
      </CollapsibleContent>
    </Collapsible>
  );
}
