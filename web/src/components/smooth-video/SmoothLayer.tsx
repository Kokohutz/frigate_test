import { useEffect, useRef } from "react";
import PictureFrame from "@/components/detection/PictureFrame";
import { useSmoothVideo } from "@/hooks/use-smooth-video";
import { SmoothVideo } from "@/lib/smooth-video/smoothVideo";

type SmoothLayerProps = {
  className?: string;
  /** Null while there's none. */
  video: HTMLVideoElement | null;
  /** Width divided by height of the picture. */
  aspect: number;
};

/** Covers a video with a smoother version of it, if this device is meant to. */
export default function SmoothLayer({
  className,
  video,
  aspect,
}: SmoothLayerProps) {
  const { isOffered, isOn } = useSmoothVideo();
  const holder = useRef<HTMLDivElement>(null);
  const isActive = isOffered && isOn && video !== null;

  useEffect(() => {
    if (!isActive) {
      return;
    }

    const smooth = new SmoothVideo(video, holder.current!);
    return () => smooth.close();
  }, [isActive, video]);

  return isActive ? (
    <PictureFrame className={className} aspect={aspect}>
      <div ref={holder} className="absolute inset-0" aria-hidden />
    </PictureFrame>
  ) : null;
}
