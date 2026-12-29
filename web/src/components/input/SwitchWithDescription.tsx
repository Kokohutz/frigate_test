import { ReactNode } from "react";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";

type SwitchWithDescriptionProps = {
  id: string;
  label: string;
  description: ReactNode;
  checked: boolean;
  disabled?: boolean;
  onCheckedChange: (checked: boolean) => void;
};

/** A switch with its name, and with a word on what it does. */
export default function SwitchWithDescription({
  id,
  label,
  description,
  checked,
  disabled = false,
  onCheckedChange,
}: SwitchWithDescriptionProps) {
  return (
    <div className="flex items-start justify-between gap-4">
      <div className="flex flex-col gap-1">
        <Label className="cursor-pointer text-sm text-primary" htmlFor={id}>
          {label}
        </Label>
        <div id={`${id}-description`} className="text-muted-foreground">
          {description}
        </div>
      </div>
      <Switch
        id={id}
        aria-describedby={`${id}-description`}
        checked={checked}
        disabled={disabled}
        onCheckedChange={onCheckedChange}
      />
    </div>
  );
}
