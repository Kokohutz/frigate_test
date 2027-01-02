import { useTranslation } from "react-i18next";
import { LuPencil } from "react-icons/lu";
import { useGuess } from "@/hooks/use-recognition";
import { canHaveName } from "@/lib/packages";
import { kindOf } from "@/lib/paths/kinds";
import { cn } from "@/lib/utils";
import NamePicker from "./NamePicker";

type NameButtonProps = {
  id: string;
  label: string;
  name?: string | null;
  className?: string;
  /** Whether it's in a dialog. */
  isNested?: boolean;
  onOpenChange?: (isOpen: boolean) => void;
};

/** Ask who it is, or let somebody correct it. */
export default function NameButton({
  id,
  label,
  name,
  className,
  isNested,
  onOpenChange,
}: NameButtonProps) {
  const { t } = useTranslation(["components/names"]);
  // nobody needs the names of all the cars that go by
  const isAsking = !name && kindOf(label) === "people";
  const guess = useGuess(isAsking ? id : null);
  const text = guess
    ? t("title.guess", { name: guess.name })
    : t(name ? "change" : isAsking ? "title.person" : "title.other");

  if (!canHaveName(label)) {
    return null;
  }

  return (
    <NamePicker
      ids={[id]}
      label={label}
      name={name}
      isNested={isNested}
      onOpenChange={onOpenChange}
    >
      <button
        className={cn(
          "flex h-8 items-center gap-1 rounded-md px-2 text-xs font-medium",
          "hover:bg-secondary-highlight focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-selected",
          isAsking ? "text-selected" : "text-muted-foreground",
          className,
        )}
        aria-label={text}
        title={text}
        onClick={(event) => event.stopPropagation()}
      >
        {isAsking ? (
          <span className="max-w-40 truncate">{text}</span>
        ) : (
          <LuPencil className="size-3.5" />
        )}
      </button>
    </NamePicker>
  );
}
