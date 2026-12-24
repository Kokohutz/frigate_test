import { ReactNode } from "react";

type MetricsCardProps = {
  title: string;
  description?: string;
  /** Something to do, at the end of the title. */
  action?: ReactNode;
  children?: ReactNode;
};

/** A part of the System page. */
export function MetricsCard({
  title,
  description,
  action,
  children,
}: MetricsCardProps) {
  return (
    <section className="rounded-lg bg-background_alt p-2.5 md:rounded-2xl">
      <div className="mb-4 flex items-start justify-between gap-2">
        <div>
          <h3 className="text-sm font-medium">{title}</h3>
          {description && (
            <p className="mt-0.5 max-w-2xl text-xs text-muted-foreground">
              {description}
            </p>
          )}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}
