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

/**
 * Let this device already know something when a page is opened.
 *
 * @param key - With the user's name, as in "streaming-settings:admin"
 */
export async function keepFromBefore(page: Page, key: string, value: unknown) {
  await page.addInitScript(
    ({ key, value }) => {
      const open = indexedDB.open("keyval-store");
      open.onupgradeneeded = () => open.result.createObjectStore("keyval");
      open.onsuccess = () => {
        open.result
          .transaction("keyval", "readwrite")
          .objectStore("keyval")
          .put(value, key);
        open.result.close();
      };
    },
    { key, value },
  );
}
