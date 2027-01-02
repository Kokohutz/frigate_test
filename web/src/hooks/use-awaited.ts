import { useLocation } from "react-router-dom";
import { awaitedAt } from "@/lib/people";

/** What somebody waits for who sees this page: names of people, or license plates. */
export function useAwaited() {
  const { pathname, search } = useLocation();
  return awaitedAt(pathname, new URLSearchParams(search));
}
