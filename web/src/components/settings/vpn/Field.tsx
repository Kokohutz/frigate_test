import { ReactNode } from "react";
import { Label } from "@/components/ui/label";

type FieldProps = {
  id: string;
  label: string;
  help?: string;
  error?: string | null;
  children: ReactNode;
};

/** Something to fill in, with its name above and an explanation below. */
export default function Field({
  id,
  label,
  help,
  error,
  children,
}: FieldProps) {
  return (
    <div className="space-y-1">
      <Label htmlFor={id}>{label}</Label>
      {children}
      {error ? (
        <p className="text-xs text-destructive">{error}</p>
      ) : (
        help && <p className="text-xs text-muted-foreground">{help}</p>
      )}
    </div>
  );
}
