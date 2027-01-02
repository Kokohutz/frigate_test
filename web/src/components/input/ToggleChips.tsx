import type { ReactNode } from "react";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { cn } from "@/lib/utils";

export type ChipOption<T extends string> = {
  value: T;
  text: string;
  icon?: ReactNode;
};

type ToggleChipsProps<T extends string> = {
  /** What's chosen here, for screen readers. */
  label: string;
  options: ChipOption<T>[];
  chosen: T[];
  /** Gets them in the order in which they are shown. */
  onChange: (chosen: T[]) => void;
  /** Whether it's always exactly one of them. */
  isSingle?: boolean;
  disabled?: boolean;
  className?: string;
};

/** A few things of which some can be chosen, all of them to be seen at once. */
export default function ToggleChips<T extends string>({
  label,
  options,
  chosen,
  onChange,
  isSingle = false,
  disabled,
  className,
}: ToggleChipsProps<T>) {
  const frame = {
    "aria-label": label,
    className: cn("flex-wrap justify-start gap-2", className),
    variant: "outline",
    size: "sm",
    disabled,
  } as const;
  const chips = options.map(({ value, text, icon }) => (
    <ToggleGroupItem
      key={value}
      value={value}
      className="gap-2 text-primary data-[state=on]:border-selected data-[state=on]:bg-selected/15 data-[state=on]:text-primary hover:text-primary data-[state=on]:hover:bg-selected/25"
    >
      {icon}
      {text}
    </ToggleGroupItem>
  ));

  return isSingle ? (
    <ToggleGroup
      {...frame}
      type="single"
      value={chosen[0] ?? ""}
      onValueChange={(value) => value && onChange([value as T])}
    >
      {chips}
    </ToggleGroup>
  ) : (
    <ToggleGroup
      {...frame}
      type="multiple"
      value={chosen}
      onValueChange={(values) =>
        onChange(
          options
            .map(({ value }) => value)
            .filter((value) => values.includes(value)),
        )
      }
    >
      {chips}
    </ToggleGroup>
  );
}
