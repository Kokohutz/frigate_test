import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { useRemoteOffer } from "@/hooks/use-remote-offer";
import { cn } from "@/lib/utils";

type RemoteOfferProps = {
  className?: string;
  offer: ReturnType<typeof useRemoteOffer>;
  onSetUp: () => void;
};

/** Tells once that a camera can be moved or talked through, if that isn't set up. */
export default function RemoteOffer({
  className,
  offer,
  onSetUp,
}: RemoteOfferProps) {
  const { t } = useTranslation(["views/live"]);
  const { move, talk, isClosed, isShown, decline } = offer;

  if (!isShown) {
    return null;
  }

  return (
    <div
      className={cn(
        "flex flex-wrap items-center justify-between gap-x-4 gap-y-2 text-sm text-primary",
        className,
      )}
      data-testid="remote-offer"
    >
      <p className="min-w-40 flex-1 text-pretty">
        {move && talk
          ? t("remote.offer.both")
          : move
            ? t("remote.offer.move")
            : isClosed
              ? t("remote.offer.closed")
              : t("remote.offer.talk")}
      </p>
      <div className="flex gap-2">
        <Button size="sm" variant="ghost" onClick={decline}>
          {t("remote.offer.notNow")}
        </Button>
        <Button size="sm" variant="select" onClick={onSetUp}>
          {isClosed && !move
            ? t("remote.offer.showHow")
            : t("remote.offer.setUp")}
        </Button>
      </div>
    </div>
  );
}
