import NavItem from "./NavItem";
import { WORD_BELOW } from "./style";
import { useTranslation } from "react-i18next";
import { IoIosWarning } from "react-icons/io";
import { Drawer, DrawerContent, DrawerTrigger } from "../ui/drawer";
import { useLayoutEffect, useRef, useState } from "react";
import useStatusMessages from "@/hooks/use-status-messages";
import StatusMessageList from "../StatusMessageList";
import { useIsAdmin } from "@/hooks/use-is-admin";
import GeneralSettings from "../menu/GeneralSettings";
import useNavigation from "@/hooks/use-navigation";
import { cn } from "@/lib/utils";
import { isMobile } from "react-device-detect";
import { isPWA } from "@/utils/isPWA";

function Bottombar() {
  const navItems = useNavigation("secondary");

  // Render 48px touch targets when they fit with even spacing, otherwise fall
  // back to the compact size. Measured against the live bar width and icon
  // count (which varies with enabled nav items and the status alert).
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [large, setLarge] = useState(false);
  // icons alone are hard to understand
  const [hasWords, setHasWords] = useState(false);

  useLayoutEffect(() => {
    const el = containerRef.current;
    if (!el) {
      return;
    }

    const TARGET = 48; // standard bottom-nav touch target (px)
    const MIN_GAP = 8; // minimum spacing between targets (px)
    const WORD = 48; // room for the word below an icon (px)

    const compute = () => {
      const count = el.children.length;
      if (count === 0) {
        return;
      }
      const needed = count * TARGET + Math.max(count - 1, 0) * MIN_GAP;
      setLarge(needed <= el.clientWidth);
      setHasWords(count * WORD <= el.clientWidth);
    };

    compute();

    const resize = new ResizeObserver(compute);
    resize.observe(el);
    // recompute when items are added/removed (e.g. the status alert appears)
    const mutation = new MutationObserver(compute);
    mutation.observe(el, { childList: true });

    return () => {
      resize.disconnect();
      mutation.disconnect();
    };
  }, [navItems]);

  return (
    <div
      ref={containerRef}
      className={cn(
        "absolute inset-x-2 bottom-0 flex h-16 flex-row items-center justify-between",
        isMobile &&
          (isPWA
            ? "h-[calc(3rem+env(safe-area-inset-bottom))] pb-[env(safe-area-inset-bottom)] md:h-[calc(4rem+env(safe-area-inset-bottom))]"
            : "h-12 md:h-16 md:pb-2"),
      )}
    >
      {navItems.map((item) => (
        <NavItem
          key={item.id}
          large={large}
          hasWord={hasWords}
          className="p-2"
          item={item}
          Icon={item.icon}
        />
      ))}
      <GeneralSettings large={large} hasWord={hasWords} className="p-2" />
      <StatusAlertNav large={large} hasWord={hasWords} className="p-2" />
    </div>
  );
}

type StatusAlertNavProps = {
  className?: string;
  large?: boolean;
  hasWord?: boolean;
};
function StatusAlertNav({ className, large, hasWord }: StatusAlertNavProps) {
  const { t } = useTranslation(["common"]);
  const messages = useStatusMessages();

  const isAdmin = useIsAdmin();

  // problems link to admin-only pages
  if (!isAdmin || messages.length === 0) {
    return;
  }

  return (
    <Drawer>
      <DrawerTrigger asChild>
        <div
          data-testid="status-alert-trigger"
          className={cn(
            "flex flex-col items-center justify-center p-2",
            large && "size-12",
            hasWord && WORD_BELOW,
          )}
        >
          <IoIosWarning
            className={cn(
              "text-danger md:m-[6px]",
              large && !hasWord ? "size-6" : "size-5",
            )}
          />
          {hasWord && (
            <span className="w-full truncate">{t("menu.problems")}</span>
          )}
        </div>
      </DrawerTrigger>
      <DrawerContent
        className={cn(
          "mx-1 max-h-[75dvh] overflow-hidden rounded-t-2xl",
          className,
        )}
      >
        <StatusMessageList
          messages={messages}
          className="scrollbar-container w-full overflow-y-auto overflow-x-hidden px-4 py-4"
        />
      </DrawerContent>
    </Drawer>
  );
}

export default Bottombar;
