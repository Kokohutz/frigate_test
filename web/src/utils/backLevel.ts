/**
 * How many parts of the page wait for the browser's Back button, each on top of those
 * before it. That button should only close the topmost one, but all of them hear about
 * it, the lowest one first.
 */
let level = 0;

/** What was opened at a lower level than this one is covered. */
export function getBackLevel(): number {
  return level;
}

/** Cover everything that's there. Call the result once when that's over. */
export function coverBack(): () => void {
  level++;

  return () => {
    level--;
  };
}
