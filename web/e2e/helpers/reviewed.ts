import { expect } from "@playwright/test";
import type { FrigateApp } from "../fixtures/frigate-test";

/** Turns on, for this user, that what has been watched is ticked off. */
export async function tickOffWatched(app: FrigateApp) {
  await app.goto("/settings?page=uiSettings");
  const toggle = app.page.getByRole("switch", { name: "Tick off what" });
  await toggle.click();
  await expect(toggle).toBeChecked();
  // it's kept by the browser, which takes a moment
  await expect
    .poll(() =>
      app.page.evaluate(
        () =>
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
                  keys.result.some((key) =>
                    String(key).startsWith("tracksReviewed"),
                  ),
                );
              };
            };
          }),
      ),
    )
    .toBe(true);
}
