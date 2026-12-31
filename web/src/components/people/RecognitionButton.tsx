import { useState } from "react";
import { useTranslation } from "react-i18next";
import { LuScanFace } from "react-icons/lu";
import PlatformAwareDialog from "@/components/overlay/dialog/PlatformAwareDialog";
import { Button } from "@/components/ui/button";
import { useRecognitionState } from "@/hooks/use-recognition";
import { cn } from "@/lib/utils";
import RecognitionPanel from "./RecognitionPanel";

/** Says whether people are recognized, and opens what can be done about it. For admins. */
export default function RecognitionButton() {
  const { t } = useTranslation(["views/people"]);
  const state = useRecognitionState();
  const [isOpen, setIsOpen] = useState(false);

  if (!state?.available) {
    return null;
  }

  const text = t(state.enabled ? "recognition.on" : "recognition.off");

  return (
    <PlatformAwareDialog
      open={isOpen}
      onOpenChange={setIsOpen}
      trigger={
        <Button size="sm" className="gap-2" aria-label={text} title={text}>
          <LuScanFace
            className={cn("size-4", state.enabled && "text-selected")}
            aria-hidden
          />
          <span className="max-sm:hidden">{text}</span>
        </Button>
      }
      contentClassName="scrollbar-container max-h-[75dvh] w-full overflow-y-auto p-4 md:w-96"
      content={<RecognitionPanel />}
    />
  );
}
