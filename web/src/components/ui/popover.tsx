import * as React from "react";
import * as PopoverPrimitive from "@radix-ui/react-popover";

import { useFullscreenContainer } from "@/hooks/use-fullscreen";
import { exceptToasts } from "@/lib/toasts";
import { cn } from "@/lib/utils";

const Popover = PopoverPrimitive.Root;

const PopoverTrigger = PopoverPrimitive.Trigger;

const PopoverAnchor = PopoverPrimitive.Anchor;

const PopoverContent = React.forwardRef<
  React.ElementRef<typeof PopoverPrimitive.Content>,
  React.ComponentPropsWithoutRef<typeof PopoverPrimitive.Content> & {
    container?: HTMLElement | null;
    disablePortal?: boolean;
  }
>(
  (
    {
      className,
      container,
      disablePortal = false,
      align = "center",
      sideOffset = 4,
      collisionPadding = 8,
      onInteractOutside,
      onCloseAutoFocus,
      ...props
    },
    ref,
  ) => {
    const fullscreenContainer = useFullscreenContainer();
    const content = (
      <PopoverPrimitive.Content
        ref={ref}
        align={align}
        sideOffset={sideOffset}
        collisionPadding={collisionPadding}
        className={cn(
          "scrollbar-container z-50 max-h-[var(--radix-popover-content-available-height)] w-72 max-w-[calc(100vw-1rem)] overflow-y-auto rounded-lg border bg-popover p-4 text-popover-foreground shadow-md outline-none data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0 data-[state=closed]:zoom-out-95 data-[state=open]:zoom-in-95 data-[side=bottom]:slide-in-from-top-2 data-[side=left]:slide-in-from-right-2 data-[side=right]:slide-in-from-left-2 data-[side=top]:slide-in-from-bottom-2",
          className,
        )}
        onInteractOutside={exceptToasts(onInteractOutside)}
        onCloseAutoFocus={(event) => {
          onCloseAutoFocus?.(event);

          // it's gone by now, so somebody has already gone on with something else
          if (document.activeElement !== document.body) {
            event.preventDefault();
          }
        }}
        {...props}
      />
    );

    if (disablePortal) {
      return content;
    }

    return (
      <PopoverPrimitive.Portal container={container ?? fullscreenContainer}>
        {content}
      </PopoverPrimitive.Portal>
    );
  },
);
PopoverContent.displayName = PopoverPrimitive.Content.displayName;

export { Popover, PopoverTrigger, PopoverAnchor, PopoverContent };
