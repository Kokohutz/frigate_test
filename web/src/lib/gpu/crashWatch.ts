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
  /** Whoever needs it at the moment. Several pictures can be on screen at once. */
  private readonly users = new Set<object>();

  constructor(private readonly name: string) {
    // this storage belongs to the tab and outlives a crash of its page
    this.hasCrashed = sessionStorage.getItem(keyOf(name)) !== null;
    sessionStorage.removeItem(keyOf(name));

    // Leaving the page is no crash. Neither is it if the browser throws away a page that
    // nobody sees, to save memory.
    window.addEventListener("pagehide", () => this.note(false));
    document.addEventListener("visibilitychange", () => this.update());
  }

  start(user: object): void {
    this.users.add(user);
    this.update();
  }

  stop(user: object): void {
    this.users.delete(user);
    this.update();
  }

  private update(): void {
    this.note(this.users.size > 0 && document.visibilityState === "visible");
  }

  private note(isRunning: boolean): void {
    if (isRunning) {
      sessionStorage.setItem(keyOf(this.name), "yes");
    } else {
      sessionStorage.removeItem(keyOf(this.name));
    }
  }
}
