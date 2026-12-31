import * as React from "react";
import * as ProgressPrimitive from "@radix-ui/react-progress";

import { cn } from "@/lib/utils";

const Progress = React.forwardRef<
  React.ElementRef<typeof ProgressPrimitive.Root>,
  React.ComponentPropsWithoutRef<typeof ProgressPrimitive.Root>
>(({ className, value, ...props }, ref) => {
  // screen readers are told as well, and that only works from 0 to 100
  const done = Math.min(Math.max(value || 0, 0), 100);

  return (
    <ProgressPrimitive.Root
      ref={ref}
      className={cn(
        // can be seen on every background, also in a popover
        "relative h-4 w-full overflow-hidden rounded-full bg-muted-foreground/25",
        className,
      )}
      value={done}
      {...props}
    >
      <ProgressPrimitive.Indicator
        className="h-full w-full flex-1 bg-primary transition-all"
        style={{ transform: `translateX(-${100 - done}%)` }}
      />
    </ProgressPrimitive.Root>
  );
});
Progress.displayName = ProgressPrimitive.Root.displayName;

export { Progress };
