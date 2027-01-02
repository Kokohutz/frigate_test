import { type ReactNode, useMemo, useRef } from "react";
import {
  Popover,
  PopoverAnchor,
  PopoverContent,
} from "@/components/ui/popover";
import { tileIdOf } from "@/lib/people";

type DetailsPopoverProps = {
  /** Of the sighting that it's next to, null if it's closed. */
  id: string | null;
  className: string;
  onClose: () => void;
  children: ReactNode;
};

/** Stays open while somebody goes from one picture to another. */
export default function DetailsPopover({
  id,
  className,
  onClose,
  children,
}: DetailsPopoverProps) {
  const lastPlace = useRef(new DOMRect());
  const anchor = useMemo(
    () => ({
      current: {
        // the picture may be gone already, or not there yet
        getBoundingClientRect: () => {
          const tile = id && document.getElementById(tileIdOf(id));
          lastPlace.current = tile
            ? tile.getBoundingClientRect()
            : lastPlace.current;
          return lastPlace.current;
        },
      },
    }),
    [id],
  );

  return (
    <Popover open={!!id} onOpenChange={(isOpen) => !isOpen && onClose()}>
      <PopoverAnchor virtualRef={anchor} />
      <PopoverContent
        className={className}
        side="right"
        sideOffset={12}
        updatePositionStrategy="always"
        onInteractOutside={(event) => {
          // another picture takes its place
          if ((event.target as Element).closest("[id^=sighting-]")) {
            event.preventDefault();
          }
        }}
      >
        {children}
      </PopoverContent>
    </Popover>
  );
}
