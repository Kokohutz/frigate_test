/** From this page's clock, which never jumps, to the server's one. */
let offset = Date.now() - performance.now();

/**
 * The server's clock, in milliseconds since 1970. The one of a tablet on the wall can
 * be wrong by hours, or be set right all of a sudden.
 */
export const serverClock = {
  now(): number {
    return performance.now() + offset;
  },

  /** @param date What the header of an answer says that has just arrived */
  adjust(date: string): void {
    const time = Date.parse(date);

    if (!isNaN(time)) {
      // without the fraction of the second, so it's half a second later on average
      offset = time + 500 - performance.now();
    }
  },

  /** Tell when something was by this device's own clock. */
  toDevice(time: number): number {
    return time - serverClock.now() + Date.now();
  },
};
