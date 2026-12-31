/**
 * Next to the list of people. All of it scrolls on phones, and only the pictures where
 * there's more room. It's a bit wider than what's in it, for the outlines around them.
 */
export const COLUMN =
  "scrollbar-container -mx-2 flex min-w-0 flex-1 flex-col overflow-y-auto px-2 md:-mx-1 md:px-1 md:tall:overflow-hidden";

/** The part of it with the pictures. */
export const SCROLLER =
  "scrollbar-container flex-1 md:tall:-mx-1 md:tall:min-h-0 md:tall:overflow-y-auto md:tall:px-1";
