import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { newAbilities, useCameraAbilities } from "@/hooks/use-camera-abilities";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { useUserPersistence } from "@/hooks/use-user-persistence";
import { cn } from "@/lib/utils";

type RemoteOfferProps = {
  className?: string;
  camera: string;
  onSetUp: () => void;
};

/** Tells once that a camera can be moved or talked through, if that isn't set up. */
export default function RemoteOffer({
  className,
  camera,
  onSetUp,
}: RemoteOfferProps) {
  const { t } = useTranslation(["views/live"]);
  const isAdmin = useIsAdmin();
  const [isDeclined, setIsDeclined, isLoaded] = useUserPersistence<boolean>(
    `${camera}-remote-declined`,
    false,
  );
  const isWanted = isAdmin && isLoaded && !isDeclined;
  const { data } = useCameraAbilities(camera, isWanted);
  const { move, talk } = newAbilities(data);

  if (!isWanted || (!move && !talk)) {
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
            : t("remote.offer.talk")}
      </p>
      <div className="flex gap-2">
        <Button size="sm" variant="ghost" onClick={() => setIsDeclined(true)}>
          {t("remote.offer.notNow")}
        </Button>
        <Button size="sm" variant="select" onClick={onSetUp}>
          {t("remote.offer.setUp")}
        </Button>
      </div>
    </div>
  );
}
