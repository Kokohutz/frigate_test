/**
 * Lets only one kind of work go on at a time, so that all of them together don't take
 * more than their share. Whatever somebody waits for goes first.
 */
import { waitFor } from "./waitFor";

export interface TurnTaker {
  /** Whether somebody waits for it. */
  readonly isUrgent: boolean;
  /** Called when it has its turn, and somebody waits for that or for others. */
  hurry(): void;
}

type Place = { taker: TurnTaker; start: () => void };

class Turns {
  private current: Place | null = null;
  private readonly line: Place[] = [];

  /** Whether the one that has its turn should be as fast as it can. */
  get isUrgent(): boolean {
    return !!this.current?.taker.isUrgent || this.hasUrgent;
  }

  /** Whether somebody waits for work that hasn't got its turn. */
  private get hasUrgent(): boolean {
    return this.line.some(({ taker }) => taker.isUrgent);
  }

  /**
   * Wait until it's somebody's turn.
   *
   * @returns Ends it
   */
  async take(taker: TurnTaker, signal: AbortSignal): Promise<() => void> {
    const place: Place = { taker, start: () => {} };
    const leave = () => {
      if (this.current === place) {
        this.current = null;
        this.startNext();
      } else if (this.line.includes(place)) {
        this.line.splice(this.line.indexOf(place), 1);
      }
    };

    try {
      await waitFor<void>(signal, (resolve) => {
        place.start = resolve;
        this.line.push(place);
        this.startNext();
        this.update();
        return () => {};
      });
    } catch (error) {
      leave();
      throw error;
    }

    return leave;
  }

  /** Whether somebody should let others go first, although it's in the middle of it. */
  mustLetPass(taker: TurnTaker): boolean {
    return !taker.isUrgent && this.hasUrgent;
  }

  /** Has to be called whenever something may have become urgent. */
  update(): void {
    if (this.isUrgent) {
      this.current?.taker.hurry();
    }
  }

  private startNext(): void {
    if (this.current || this.line.length === 0) {
      return;
    }

    const urgent = this.line.findIndex(({ taker }) => taker.isUrgent);
    [this.current] = this.line.splice(Math.max(0, urgent), 1);
    this.current.start();
  }
}

export const turns = new Turns();
