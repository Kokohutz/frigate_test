import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { LuExternalLink } from "react-icons/lu";
import { Button } from "@/components/ui/button";

type OutsideLinkProps = {
  href: string;
  /** Says more than the text, for screen readers. */
  label?: string;
  children: ReactNode;
};

/** A button that leads to a page of the own Home Assistant. */
export default function OutsideLink({
  href,
  label,
  children,
}: OutsideLinkProps) {
  const { t } = useTranslation(["views/homeAssistant"]);

  return (
    <Button
      asChild
      className="h-auto min-h-9 max-w-full gap-2 self-start whitespace-normal py-1.5 text-left"
      variant="outline"
      size="sm"
    >
      <a
        href={href}
        target="_blank"
        rel="noopener noreferrer"
        aria-label={label && `${label} (${t("opensOutside")})`}
      >
        {children}
        <LuExternalLink aria-hidden className="size-3.5 shrink-0" />
      </a>
    </Button>
  );
}
