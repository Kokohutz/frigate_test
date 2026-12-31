import { expect } from "@playwright/test";
import type { FrigateApp } from "../fixtures/frigate-test";
import { expectKept } from "./kept";

/** Turns on, for this user, that what has been watched is ticked off. */
export async function tickOffWatched(app: FrigateApp) {
  await app.goto("/settings?page=uiSettings");
  const toggle = app.page.getByRole("switch", { name: "Tick off what" });
  await toggle.click();
  await expect(toggle).toBeChecked();
  await expectKept(app.page, "tracksReviewed");
}
