/**
 * Remembers what was running on the GPU when a page crashed.
 *
 * If that takes too much memory or upsets the driver, browsers throw the page away and
 * load it again. It would then start the same thing again, crash again, and so on.
 */

const keyOf = (name: string) => `gpu-running-${name}`;

export class CrashWatch {
  /** Whether the page has crashed while it was running. */
  readonly hasCrashed: boolean;
  private isRunning = false;

  constructor(private readonly name: string) {
    // this storage belongs to the tab and outlives a crash of its page
    this.hasCrashed = sessionStorage.getItem(keyOf(name)) !== null;
    sessionStorage.removeItem(keyOf(name));

    // Leaving the page is no crash. Neither is it if the browser throws away a page that
    // nobody sees, to save memory.
    window.addEventListener("pagehide", () => this.note(false));
    document.addEventListener("visibilitychange", () =>
      this.note(this.isRunning && document.visibilityState === "visible"),
    );
  }

  start(): void {
    this.isRunning = true;
    this.note(document.visibilityState === "visible");
  }

  stop(): void {
    this.isRunning = false;
    this.note(false);
  }

  private note(isRunning: boolean): void {
    if (isRunning) {
      sessionStorage.setItem(keyOf(this.name), "yes");
    } else {
      sessionStorage.removeItem(keyOf(this.name));
    }
  }
}
