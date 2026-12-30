import {
  hasTalkToSetUp,
  newAbilities,
  useCameraAbilities,
} from "@/hooks/use-camera-abilities";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { useUserPersistence } from "@/hooks/use-user-persistence";

/**
 * What an admin could turn on for a camera, and whether to tell that by itself.
 *
 * @param canTalk Whether it's already possible to talk through the camera
 */
export function useRemoteOffer(camera: string, canTalk: boolean) {
  const isAdmin = useIsAdmin();
  const [isDeclined, setIsDeclined, isLoaded] = useUserPersistence<boolean>(
    `${camera}-remote-declined`,
    false,
  );
  const isAsked = isAdmin && isLoaded && !isDeclined;
  const { data } = useCameraAbilities(camera, isAsked);
  const { move, talk } = newAbilities(data);
  const isClosed = data?.talk_trouble === "closed";
  const isShown = isAsked && (move || hasTalkToSetUp(data));
  // who has declined the offer may still change their mind
  const isUnclear = data ? data.state !== "found" : !!isDeclined;

  return {
    move,
    talk,
    /** The camera has a speaker, but doesn't let Frigate use it. */
    isClosed,
    isShown,
    /** Whether to leave a button for it, as the offer isn't there. */
    hasTalkButton: isAdmin && !canTalk && !isShown && isUnclear,
    decline: () => setIsDeclined(true),
  };
}
