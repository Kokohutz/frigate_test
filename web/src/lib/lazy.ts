import { lazy as reactLazy } from "react";

const SECOND_TRY_MS = 500;

/**
 * React's lazy() with a second try. A proxy in front of Frigate can close the
 * connection while a page is loading, and asking again is all it takes then.
 */
export const lazy: typeof reactLazy = (load) =>
  reactLazy(() =>
    load().catch(async (error) => {
      // Vite asks for a stylesheet only once, so the page would come without it
      if (String(error).includes("preload CSS")) {
        throw error;
      }

      await new Promise((resolve) => setTimeout(resolve, SECOND_TRY_MS));
      return load();
    }),
  );
