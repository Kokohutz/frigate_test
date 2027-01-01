import type { Locator } from "@playwright/test";
import type { FrigateApp } from "../fixtures/frigate-test";
import type { Place } from "../../src/lib/paths/way";
import { placeOf } from "./place";

const STEPS = 5;

/**
 * Drag something from one place in a picture to another, with the mouse or with a finger.
 * Only a finger shows whether the page scrolls away below it.
 */
export async function dragOn(
  { page, isMobile }: FrigateApp,
  picture: Locator,
  from: Place,
  to: Place,
) {
  await picture.evaluate((picture) =>
    picture.scrollIntoView({ block: "center" }),
  );
  const box = await placeOf(picture);
  const at = (share: number) => ({
    x: box.x + (from[0] + (to[0] - from[0]) * share) * box.width,
    y: box.y + (from[1] + (to[1] - from[1]) * share) * box.height,
  });
  const steps = Array.from({ length: STEPS }, (_, i) => at((i + 1) / STEPS));

  if (!isMobile) {
    const { x, y } = at(0);
    await page.mouse.move(x, y);
    await page.mouse.down();

    for (const { x, y } of steps) {
      await page.mouse.move(x, y);
    }

    await page.mouse.up();
    return;
  }

  const browser = await page.context().newCDPSession(page);
  const touch = (
    type: "touchStart" | "touchMove" | "touchEnd",
    ...touchPoints: { x: number; y: number }[]
  ) => browser.send("Input.dispatchTouchEvent", { type, touchPoints });
  await touch("touchStart", at(0));

  for (const step of steps) {
    await touch("touchMove", step);
  }

  await touch("touchEnd");
  await browser.detach();
}
