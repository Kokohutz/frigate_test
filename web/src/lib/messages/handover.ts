import type { MessageRule } from "@/types/messages";

/**
 * A rule that another page has prepared for the settings. The browser's history isn't
 * the place for it, or it would come back each time somebody goes back there.
 */
let prepared: MessageRule | null = null;

export function handOver(rule: MessageRule) {
  prepared = rule;
}

/** Look at it. It stays there, as React may ask for it twice. */
export function getHandedOver(): MessageRule | null {
  return prepared;
}

export function forgetHandedOver() {
  prepared = null;
}
