import { NavLink } from "react-router-dom";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { isDesktop } from "react-device-detect";
import { TooltipPortal } from "@radix-ui/react-tooltip";
import { WORD_BELOW } from "./style";
import { NavData } from "@/types/navigation";
import { IconType } from "react-icons";
import { cn } from "@/lib/utils";
import { useTranslation } from "react-i18next";

const variants = {
  primary: {
    active: "font-bold text-white bg-selected hover:bg-selected/80",
    inactive: "text-secondary-foreground bg-secondary hover:bg-muted",
  },
  secondary: {
    active: "font-bold text-selected",
    inactive: "text-secondary-foreground",
  },
};

type NavItemProps = {
  className?: string;
  item: NavData;
  Icon: IconType;
  onClick?: () => void;
  large?: boolean;
  /** Show the name below the icon. */
  hasWord?: boolean;
};

export default function NavItem({
  className,
  item,
  Icon,
  onClick,
  large,
  hasWord,
}: NavItemProps) {
  const { t } = useTranslation(["common"]);
  if (item.enabled == false) {
    return;
  }

  const content = (
    <NavLink
      to={item.url}
      onClick={onClick}
      aria-label={t(item.title)}
      className={({ isActive }) =>
        cn(
          "flex flex-col items-center justify-center rounded-lg p-[6px]",
          className,
          large && "size-12",
          variants[item.variant ?? "primary"][isActive ? "active" : "inactive"],
          hasWord && WORD_BELOW,
        )
      }
    >
      <Icon
        className={cn("shrink-0", large && !hasWord ? "size-6" : "size-5")}
      />
      {hasWord && <span className="w-full truncate">{t(item.title)}</span>}
    </NavLink>
  );

  if (isDesktop) {
    return (
      <Tooltip>
        <TooltipTrigger asChild>
          {/* a button around the link would be one more stop for the keyboard */}
          <span className="inline-block">{content}</span>
        </TooltipTrigger>
        <TooltipPortal>
          <TooltipContent side="right">
            <p>{t(item.title)}</p>
          </TooltipContent>
        </TooltipPortal>
      </Tooltip>
    );
  }

  return content;
}
