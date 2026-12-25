import { TooltipPortal } from "@radix-ui/react-tooltip";
import { ComponentProps } from "react";
import { IconType } from "react-icons";
import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";

type AutoViewButtonProps = Omit<ComponentProps<"button">, "children"> & {
  icon: IconType;
  label: string;
};

/** An icon in the bar at the bottom. */
export default function AutoViewButton({
  icon: Icon,
  label,
  ...props
}: AutoViewButtonProps) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          {...props}
          className="size-10 p-0 text-neutral-300"
          variant="ghost"
          aria-label={label}
        >
          <Icon className="size-5" />
        </Button>
      </TooltipTrigger>
      <TooltipPortal>
        <TooltipContent className="dark">{label}</TooltipContent>
      </TooltipPortal>
    </Tooltip>
  );
}
