import { ComponentProps, useCallback, useEffect, useRef } from "react";
import { cn } from "@/lib/utils";

type HoldButtonProps = Omit<
  ComponentProps<"button">,
  "onClick" | "type" | "children"
> & {
  children: React.ReactNode;
  onPress: () => void;
  /** Always follows, also if the finger has left the button or the window is gone. */
  onRelease: () => void;
  /** Instead of that if something else has ended it, such as a call. */
  onCancel?: () => void;
};

/** A button for what happens as long as it's held, with a finger, a mouse or a key. */
export default function HoldButton({
  className,
  children,
  onPress,
  onRelease,
  onCancel = onRelease,
  disabled,
  ...props
}: HoldButtonProps) {
  const isDown = useRef(false);
  const canceled = useRef(onCancel);
  canceled.current = onCancel;

  const press = () => {
    if (!isDown.current) {
      isDown.current = true;
      onPress();
    }
  };

  const release = () => {
    if (isDown.current) {
      isDown.current = false;
      onRelease();
    }
  };

  const cancel = useCallback(() => {
    if (isDown.current) {
      isDown.current = false;
      canceled.current();
    }
  }, []);

  useEffect(() => {
    window.addEventListener("blur", cancel);
    return () => {
      window.removeEventListener("blur", cancel);
      cancel();
    };
  }, [cancel]);

  useEffect(() => {
    if (disabled) {
      cancel();
    }
  }, [disabled, cancel]);

  return (
    <button
      type="button"
      className={cn(
        "touch-none select-none outline-none [-webkit-touch-callout:none] focus-visible:ring-2 focus-visible:ring-selected disabled:opacity-50",
        className,
      )}
      disabled={disabled}
      onPointerDown={(event) => {
        if (event.button === 0) {
          event.currentTarget.setPointerCapture(event.pointerId);
          press();
        }
      }}
      onPointerUp={release}
      onPointerCancel={cancel}
      onLostPointerCapture={cancel}
      onContextMenu={(event) => event.preventDefault()}
      onKeyDown={(event) => {
        if (event.key === " " || event.key === "Enter") {
          event.preventDefault();
          press();
        }
      }}
      onKeyUp={(event) => {
        if (event.key === " " || event.key === "Enter") {
          release();
        }
      }}
      onBlur={cancel}
      {...props}
    >
      {children}
    </button>
  );
}
