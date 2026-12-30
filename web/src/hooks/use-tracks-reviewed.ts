import { useUserPersistence } from "./use-user-persistence";

export const TRACKS_REVIEWED_KEY = "tracksReviewed";

/**
 * Whether this user ticks off what they have watched. Without it, nothing is marked as
 * reviewed and nothing disappears from the lists, so that it can be watched again.
 */
export function useTracksReviewed() {
  const [tracksReviewed, setTracksReviewed, loaded] = useUserPersistence(
    TRACKS_REVIEWED_KEY,
    false,
  );

  return { tracksReviewed: tracksReviewed ?? false, setTracksReviewed, loaded };
}
