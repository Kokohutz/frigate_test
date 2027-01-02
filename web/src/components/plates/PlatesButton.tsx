import { useState } from "react";
import { useTranslation } from "react-i18next";
import { LuRectangleEllipsis } from "react-icons/lu";
import PlatformAwareDialog from "@/components/overlay/dialog/PlatformAwareDialog";
import { Button } from "@/components/ui/button";
import { usePlatesState } from "@/hooks/use-plates";
import { cn } from "@/lib/utils";
import PlatesPanel from "./PlatesPanel";

/** Says whether plates are read, and opens what can be done about it. For admins. */
export default function PlatesButton() {
  const { t } = useTranslation(["views/plates"]);
  const state = usePlatesState();
  const [isOpen, setIsOpen] = useState(false);

  if (!state?.available) {
    return null;
  }

  const text = t(state.enabled ? "on" : "off");

  return (
    <PlatformAwareDialog
      open={isOpen}
      onOpenChange={setIsOpen}
      trigger={
        <Button size="sm" className="gap-2" aria-label={text} title={text}>
          <LuRectangleEllipsis
            className={cn("size-4", state.enabled && "text-selected")}
            aria-hidden
          />
          <span className="max-sm:hidden">{text}</span>
        </Button>
      }
      contentClassName="scrollbar-container max-h-[75dvh] w-full overflow-y-auto p-4 md:w-96"
      content={<PlatesPanel />}
    />
  );
}
