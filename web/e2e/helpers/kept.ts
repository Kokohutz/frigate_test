import { expect, type Page } from "@playwright/test";

/**
 * Wait until the browser has saved something that is only kept on this device. That
 * takes a moment, and a page that's loaded again before that never gets it.
 *
 * @param key - How its name starts, as the user's name follows
 */
export async function expectKept(page: Page, key: string) {
  await expect
    .poll(() =>
      page.evaluate(
        (key) =>
          new Promise<boolean>((resolve) => {
            const open = indexedDB.open("keyval-store");
            open.onsuccess = () => {
              const keys = open.result
                .transaction("keyval", "readonly")
                .objectStore("keyval")
                .getAllKeys();
              keys.onsuccess = () => {
                open.result.close();
                resolve(
                  keys.result.some((other) => String(other).startsWith(key)),
                );
              };
            };
          }),
        key,
      ),
    )
    .toBe(true);
}
