import { TooltipPortal } from "@radix-ui/react-tooltip";
import { useTranslation } from "react-i18next";
import { LuMonitorPlay } from "react-icons/lu";
import { Link } from "react-router-dom";
import { buttonVariants } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

type AutoViewLinkProps = {
  /**
   * floating: among the small buttons in a corner of the page
   * button: in a row of buttons at the top
   */
  variant: "floating" | "button";
};

/** Leads to the page that brings the cameras to the front where something happens. */
export default function AutoViewLink({ variant }: AutoViewLinkProps) {
  const { t } = useTranslation(["views/live"]);

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Link
          to="/auto-view"
          aria-label={t("autoView.title")}
          className={
            variant === "floating"
              ? "cursor-pointer rounded-lg bg-secondary text-secondary-foreground opacity-60 transition-all duration-300 hover:bg-muted hover:opacity-100 focus-visible:opacity-100"
              : cn(buttonVariants({ size: "sm" }), "text-secondary-foreground")
          }
        >
          <LuMonitorPlay
            className={cn("size-5", variant === "floating" && "md:m-[6px]")}
          />
        </Link>
      </TooltipTrigger>
      <TooltipPortal>
        <TooltipContent>{t("autoView.open")}</TooltipContent>
      </TooltipPortal>
    </Tooltip>
  );
}
