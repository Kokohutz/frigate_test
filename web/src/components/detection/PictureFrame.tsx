import { CSSProperties, ReactNode } from "react";
import { cn } from "@/lib/utils";

type PictureFrameProps = {
  className?: string;
  /** Width divided by height of the picture. */
  aspect: number;
  children: ReactNode;
};

/** Lies exactly on a picture that keeps its shape within the space it has. */
export default function PictureFrame({
  className,
  aspect,
  children,
}: PictureFrameProps) {
  return (
    <div
      className={cn(
        "pointer-events-none absolute inset-0 flex items-center justify-center [container-type:size]",
        className,
      )}
      style={{ "--pic-ar": aspect } as CSSProperties}
    >
      <div className="relative aspect-[var(--pic-ar)] h-auto w-[min(100%,calc(100cqh*var(--pic-ar)))]">
        {children}
      </div>
    </div>
  );
}
