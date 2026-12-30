/**
 * Notices when Frigate gets an update while this page is open. The page then still runs
 * the old program, which the new server may not understand.
 */
import axios from "axios";

type Listener = () => void;

class PageVersion {
  private readonly listeners = new Set<Listener>();
  private version: string | null = null;
  private isOutdated = false;

  readonly subscribe = (listener: Listener): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  readonly getIsOutdated = (): boolean => this.isOutdated;

  /** Compare the server with the one that this page came from. */
  async check(): Promise<void> {
    let version: string;

    try {
      version = (await axios.get<string>("version")).data;
    } catch {
      // the next connection tells
      return;
    }

    this.version ??= version;

    if (version !== this.version && !this.isOutdated) {
      this.isOutdated = true;
      this.listeners.forEach((listener) => listener());
    }
  }
}

export const pageVersion = new PageVersion();
