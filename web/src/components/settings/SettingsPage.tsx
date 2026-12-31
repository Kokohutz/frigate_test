import { ReactNode } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { LuExternalLink } from "react-icons/lu";
import Heading from "@/components/ui/heading";
import { cn } from "@/lib/utils";

type SettingsPageProps = {
  title: string;
  description?: ReactNode;
  /** Absolute docs URL shown as "Read the documentation". */
  docsUrl?: string;
  /** Primary page action (e.g. an "Add" button), shown next to the title. */
  actions?: ReactNode;
  className?: string;
  children: ReactNode;
};

/**
 * Page frame used by settings views: the same structure the upstream settings
 * pages use (title hidden on mobile, where the page header already shows it,
 * muted description, then content), so newer pages sit in the same rhythm.
 */
export default function SettingsPage({
  title,
  description,
  docsUrl,
  actions,
  className,
  children,
}: SettingsPageProps) {
  const { t } = useTranslation(["common"]);

  return (
    <div className="flex size-full flex-col md:flex-row">
      <div className="scrollbar-container order-last mb-2 mt-2 flex h-full w-full flex-col overflow-y-auto px-2 md:order-none">
        <div className="mb-5 flex max-w-5xl flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div
            className={cn(
              "flex flex-col gap-2",
              // there's no title on phones, so nothing would be left
              !description && !docsUrl && "hidden md:flex",
            )}
          >
            <Heading as="h4" className="mb-0 hidden md:block">
              {title}
            </Heading>
            {(description || docsUrl) && (
              <div className="flex max-w-3xl flex-col gap-2 text-sm text-muted-foreground">
                {description && <div>{description}</div>}
                {docsUrl && (
                  <div className="flex items-center text-primary-variant">
                    <Link
                      to={docsUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline"
                    >
                      {t("readTheDocumentation")}
                      <LuExternalLink className="ml-2 inline-flex size-3" />
                    </Link>
                  </div>
                )}
              </div>
            )}
          </div>
          {actions && <div className="shrink-0">{actions}</div>}
        </div>
        <div className={cn("flex max-w-5xl flex-col gap-6 pb-4", className)}>
          {children}
        </div>
      </div>
    </div>
  );
}

/** Grouped settings block, matching upstream's secondary-surface groups. */
export function SettingsGroup({
  title,
  description,
  className,
  children,
}: {
  title?: ReactNode;
  description?: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  return (
    <section className="flex flex-col gap-2">
      {title && <div className="text-base font-medium">{title}</div>}
      {description && (
        <p className="text-sm text-muted-foreground">{description}</p>
      )}
      <div className={cn("rounded-lg bg-secondary p-4", className)}>
        {children}
      </div>
    </section>
  );
}
