/** Moves in on a part of a picture by hand, like people do it. */
import type { Locator } from "@playwright/test";
import type { FrigateApp } from "../fixtures/frigate-test";
import type { Place } from "../../src/lib/paths/way";
import { placeOf } from "./place";

const WHEEL_STEPS = 4;
const WHEEL_STEP = -120;

/** How far two fingers are from each other, in pixels. */
const FINGERS = { from: 20, to: 70, steps: 5 };

/**
 * Magnify the picture around one of its places, with the wheel of the mouse or with two
 * fingers.
 */
export async function zoomInOn(
  { page, isMobile }: FrigateApp,
  picture: Locator,
  [left, top]: Place,
) {
  const box = await placeOf(picture);
  const x = box.x + left * box.width;
  const y = box.y + top * box.height;

  if (!isMobile) {
    await page.mouse.move(x, y);

    for (let i = 0; i < WHEEL_STEPS; i++) {
      await page.mouse.wheel(0, WHEEL_STEP);
      // one after the other, as it turns
      await page.waitForTimeout(50);
    }

    return;
  }

  const browser = await page.context().newCDPSession(page);
  const touch = (
    type: "touchStart" | "touchMove" | "touchEnd",
    distance?: number,
  ) =>
    browser.send("Input.dispatchTouchEvent", {
      type,
      touchPoints:
        distance === undefined
          ? []
          : [x - distance / 2, x + distance / 2].map((x, id) => ({ id, x, y })),
    });
  const { from, to, steps } = FINGERS;
  await touch("touchStart", from);

  for (let i = 1; i <= steps; i++) {
    await touch("touchMove", from + ((to - from) * i) / steps);
  }

  await touch("touchEnd");
  await browser.detach();
}
