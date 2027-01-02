import { useTranslation } from "react-i18next";
import {
  LuBellRing,
  LuCar,
  LuFlag,
  LuHourglass,
  LuMoonStar,
  LuPackage,
  LuPlus,
  LuSlash,
  LuUserRoundSearch,
  LuUserRoundX,
} from "react-icons/lu";
import type { IconType } from "react-icons";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { RuleText } from "@/hooks/use-rule-text";
import type { Template, TemplateKey } from "@/lib/messages/rules";
import { cn } from "@/lib/utils";

const ICONS: Record<TemplateKey, IconType> = {
  night: LuMoonStar,
  stranger: LuUserRoundSearch,
  alarm: LuBellRing,
  car: LuCar,
  package: LuPackage,
  stays: LuHourglass,
  line: LuSlash,
  unusual: LuFlag,
  nobody: LuUserRoundX,
};

type RuleTemplatesProps = {
  templates: Template[];
  text: RuleText;
  /** @param template Null to start with nothing */
  onChoose: (template: Template | null) => void;
};

/** The first rules to choose from, with a word on each of them. */
export function TemplateButtons({
  templates,
  text,
  onChoose,
}: RuleTemplatesProps) {
  const { t } = useTranslation(["views/messages"]);

  const describe = ({ key, changes: { start = "", end = "" } }: Template) => {
    switch (key) {
      case "night":
        return t("template.night.desc", {
          start: text.clockText(start),
          end: text.clockText(end),
        });
      case "nobody":
        return t("template.nobody.desc", {
          start: text.clockText(start),
          end: text.clockText(end),
        });
      default:
        return t(`template.${key}.desc`);
    }
  };

  return (
    <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
      {templates.map((template) => (
        <TemplateButton
          key={template.key}
          Icon={ICONS[template.key]}
          title={t(`template.${template.key}.title`)}
          description={describe(template)}
          onClick={() => onChoose(template)}
        />
      ))}
      <TemplateButton
        Icon={LuPlus}
        title={t("rules.scratch")}
        description={t("rules.scratchDesc")}
        onClick={() => onChoose(null)}
      />
    </ul>
  );
}

type TemplateButtonProps = {
  Icon: IconType;
  title: string;
  description: string;
  onClick: () => void;
};

function TemplateButton({
  Icon,
  title,
  description,
  onClick,
}: TemplateButtonProps) {
  return (
    <li>
      <button
        // where somebody goes on after a rule was closed
        data-add-rule
        className={cn(
          "flex size-full items-start gap-3 rounded-lg bg-background p-3 text-left transition-colors hover:bg-accent dark:bg-background_alt dark:hover:bg-accent",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        )}
        onClick={onClick}
      >
        <Icon aria-hidden className="mt-0.5 size-5 shrink-0 text-selected" />
        <span className="flex min-w-0 flex-col gap-0.5">
          <span className="text-sm font-medium text-primary">{title}</span>
          <span className="text-pretty text-sm text-muted-foreground">
            {description}
          </span>
        </span>
      </button>
    </li>
  );
}

/** The same in a menu, for one more rule. */
export function AddRule({
  templates,
  onChoose,
}: Omit<RuleTemplatesProps, "text">) {
  const { t } = useTranslation(["views/messages"]);

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          data-add-rule
          className="gap-2 self-start"
          variant="outline"
          size="sm"
        >
          <LuPlus aria-hidden className="size-4" />
          {t("rules.add")}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start">
        {templates.map((template) => {
          const Icon = ICONS[template.key];

          return (
            <DropdownMenuItem
              key={template.key}
              className="cursor-pointer gap-2 py-2"
              onSelect={() => onChoose(template)}
            >
              <Icon aria-hidden className="size-4 shrink-0" />
              {t(`template.${template.key}.title`)}
            </DropdownMenuItem>
          );
        })}
        <DropdownMenuSeparator />
        <DropdownMenuItem
          className="cursor-pointer gap-2 py-2"
          onSelect={() => onChoose(null)}
        >
          <LuPlus aria-hidden className="size-4 shrink-0" />
          {t("rules.scratch")}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
