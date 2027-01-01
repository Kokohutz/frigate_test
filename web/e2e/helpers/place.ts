/** Where something is on the page. */
import { expect, type Locator } from "@playwright/test";

type Place = NonNullable<Awaited<ReturnType<Locator["boundingBox"]>>>;

/** Waits until it's there. A video is gone for a moment when another quality loads. */
export async function placeOf(element: Locator): Promise<Place> {
  let place = null as Place | null;
  await expect
    .poll(async () => (place = await element.boundingBox()))
    .not.toBeNull();
  return place!;
}
