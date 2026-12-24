import { useEffect, useState } from "react";
import copy from "copy-to-clipboard";
import { useTranslation } from "react-i18next";
import { LuCheck, LuCopy } from "react-icons/lu";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

type CopyableCodeProps = {
  code: string;
  /** Says what the code is, for screen readers. */
  label?: string;
  className?: string;
};

/** Code with a button to copy it, which also works without HTTPS. */
export default function CopyableCode({
  code,
  label,
  className,
}: CopyableCodeProps) {
  const { t } = useTranslation(["common"]);
  const [isCopied, setIsCopied] = useState(false);

  useEffect(() => {
    if (isCopied) {
      const timeout = setTimeout(() => setIsCopied(false), 2000);
      return () => clearTimeout(timeout);
    }
  }, [isCopied]);

  return (
    <div className={cn("relative", className)}>
      <pre
        aria-label={label}
        className="scrollbar-container overflow-auto rounded-md bg-secondary p-3 pr-12 font-mono text-xs leading-relaxed"
        // scrollable with the keyboard as well
        tabIndex={0}
      >
        {code}
      </pre>
      <Button
        type="button"
        size="sm"
        variant="ghost"
        className="absolute right-1 top-1 bg-secondary hover:bg-secondary-highlight"
        aria-label={isCopied ? t("button.copiedToClipboard") : t("button.copy")}
        onClick={async () => setIsCopied(await copy(code))}
      >
        {isCopied ? (
          <LuCheck className="size-4 text-success" />
        ) : (
          <LuCopy className="size-4" />
        )}
      </Button>
      <span role="status" className="sr-only">
        {isCopied && t("button.copiedToClipboard")}
      </span>
    </div>
  );
}
