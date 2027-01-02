import { useState } from "react";
import { isMobile } from "react-device-detect";
import { useTranslation } from "react-i18next";
import { LuBellPlus, LuBellRing } from "react-icons/lu";
import { Link } from "react-router-dom";
import useSWR from "swr";
import { Button } from "@/components/ui/button";
import {
  Drawer,
  DrawerContent,
  DrawerTitle,
  DrawerTrigger,
} from "@/components/ui/drawer";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import { isToldAlready } from "@/lib/messages/rules";
import { cn } from "@/lib/utils";
import type { FrigateConfig } from "@/types/frigateConfig";
import type { MessageRule } from "@/types/messages";
import TellMeForm from "./TellMeForm";

type TellMeProps = {
  /** What it's about. Where the messages go is asked for. */
  rule: MessageRule;
  /** What to call it, if "next time" doesn't say it. */
  about?: "alarm" | "stranger" | "strange_car" | "package";
  className?: string;
};

/** Makes a rule for the messages out of what somebody is looking at. For admins only. */
export default function TellMe({ rule, about, className }: TellMeProps) {
  const { t } = useTranslation(["views/messages"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const [isOpen, setIsOpen] = useState(false);
  const isKnown = isToldAlready(config?.messages?.rules ?? [], rule);
  const title = t("tellMe.title", { context: about });
  const look = cn("max-w-full justify-start gap-2 text-primary", className);

  if (isKnown) {
    return (
      <Button asChild className={look} variant="ghost" size="sm">
        <Link to="/settings?page=messages">
          <LuBellRing aria-hidden className="size-4 shrink-0 text-selected" />
          <span className="truncate">
            {t("tellMe.known", { context: about })}
          </span>
        </Link>
      </Button>
    );
  }

  const trigger = (
    <Button className={look} variant="ghost" size="sm">
      <LuBellPlus aria-hidden className="size-4 shrink-0" />
      <span className="truncate">{title}</span>
    </Button>
  );
  const form = <TellMeForm rule={rule} onDone={() => setIsOpen(false)} />;

  return isMobile ? (
    <Drawer open={isOpen} onOpenChange={setIsOpen}>
      <DrawerTrigger asChild>{trigger}</DrawerTrigger>
      <DrawerContent
        className="max-h-[85dvh] px-4"
        aria-describedby={undefined}
      >
        <DrawerTitle className="py-4 font-medium">{title}</DrawerTitle>
        {form}
      </DrawerContent>
    </Drawer>
  ) : (
    <Popover open={isOpen} onOpenChange={setIsOpen}>
      <PopoverTrigger asChild>{trigger}</PopoverTrigger>
      <PopoverContent
        className="flex max-h-[var(--radix-popover-content-available-height)] w-96 flex-col"
        align="end"
        aria-label={title}
      >
        {form}
      </PopoverContent>
    </Popover>
  );
}
