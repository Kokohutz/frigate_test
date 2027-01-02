import type { ReactNode } from "react";

type PageMessageProps = { title: string; text?: string; children?: ReactNode };

/** What there is instead of pictures. */
export default function PageMessage({
  title,
  text,
  children,
}: PageMessageProps) {
  return (
    <div className="mx-auto flex max-w-sm flex-col items-center gap-3 py-12 text-center">
      <p className="font-medium text-primary">{title}</p>
      {text && (
        <p className="text-pretty text-sm text-muted-foreground">{text}</p>
      )}
      {children}
    </div>
  );
}
