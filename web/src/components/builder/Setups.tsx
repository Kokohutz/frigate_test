import { useTranslation } from "react-i18next";
import { LuChevronDown } from "react-icons/lu";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { SETUPS, type Setup } from "@/lib/builder/blocks";
import BlockIcon from "./BlockIcon";

type SetupsProps = {
  isOpen: boolean;
  onOpenChange: (isOpen: boolean) => void;
  onChoose: (setup: Setup) => void;
};

/** Several blocks with one click. */
export default function Setups({
  isOpen,
  onOpenChange,
  onChoose,
}: SetupsProps) {
  const { t } = useTranslation(["views/builder"]);

  return (
    <Collapsible
      open={isOpen}
      onOpenChange={onOpenChange}
      className="border-y border-secondary"
    >
      <CollapsibleTrigger className="group flex min-h-11 w-full items-center gap-2 rounded-sm text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-selected">
        <LuChevronDown
          aria-hidden
          className="size-4 shrink-0 text-muted-foreground transition-transform duration-200 group-data-[state=open]:rotate-180"
        />
        {t("setups.title")}
      </CollapsibleTrigger>
      <CollapsibleContent>
        <div className="flex flex-col gap-1.5 pb-3">
          {SETUPS.map((setup) => (
            <button
              key={setup.key}
              type="button"
              onClick={() => onChoose(setup)}
              className="flex min-h-11 items-center justify-between gap-3 rounded-lg bg-secondary px-3 text-left text-sm font-medium transition-colors hover:bg-secondary-highlight focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-selected"
            >
              {t(`setups.${setup.key}`)}
              <span className="flex shrink-0 gap-1.5 text-muted-foreground">
                {setup.kinds.map((kind) => (
                  <BlockIcon key={kind} kind={kind} className="size-4" />
                ))}
              </span>
            </button>
          ))}
        </div>
      </CollapsibleContent>
    </Collapsible>
  );
}
