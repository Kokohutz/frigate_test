import { useEffect, useEffectEvent } from "react";
import { coverBack } from "@/utils/backLevel";

/**
 * Lets the browser's Back button close a part of the page, and nothing else. What's
 * around it may wait for that button, too, like the settings on a phone.
 */
export function useCloseOnBack(onClose: () => void) {
  const close = useEffectEvent(onClose);

  useEffect(() => {
    let leave: (() => void) | null = null;

    // If they appear together, what's around it has to be first
    const timer = window.setTimeout(() => {
      leave = waitForBack(() => close());
    });

    return () => {
      window.clearTimeout(timer);
      leave?.();
    };
  }, []);
}

/** @returns What to do when something else closes it */
function waitForBack(onBack: () => void): () => void {
  const mark = crypto.getRandomValues(new Uint32Array(1))[0];
  const isAhead = () => window.history.state?.closeOnBack === mark;
  const uncover = coverBack();
  let isDone = false;

  const handleBack = () => {
    // it may also have come back to this from a later page
    if (!isAhead()) {
      window.removeEventListener("popstate", handleBack);
      isDone = true;
      uncover();
      onBack();
    }
  };

  window.history.pushState({ ...window.history.state, closeOnBack: mark }, "");
  window.addEventListener("popstate", handleBack);

  return () => {
    if (isDone) {
      return;
    }

    window.removeEventListener("popstate", handleBack);

    if (isAhead()) {
      // that's only to tidy up, so nobody else should close because of it
      window.addEventListener("popstate", uncover, { once: true });
      window.history.back();
    } else {
      // it was closed by another page, which stays
      uncover();
    }
  };
}
