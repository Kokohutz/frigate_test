/** Asks a worker things. It's started for that, and stopped when nobody asks anymore. */

type Question<Request> = { number: number; request: Request };
type Answer<Response> = { number: number } & (
  { response: Response } | { error: string }
);

type Options = {
  start: () => Worker;
  /** How many milliseconds an answer may take. The first one has to download models. */
  patience: number;
  /** For how many milliseconds the worker stays in memory after the last answer. */
  keepReady: number;
  /** Called whenever the worker is gone. */
  onStop?: () => void;
};

export function describeError(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export class WorkerCalls<Request, Response> {
  private worker: Worker | null = null;
  private readonly waiting = new Map<
    number,
    (response: Response | Error) => void
  >();
  private nextNumber = 1;
  private stopTimer: number | undefined;

  constructor(private readonly options: Options) {}

  /**
   * @param transfer What of it the worker gets instead of a copy
   * @throws An error if the worker has failed, or was stopped before it could answer
   */
  ask(request: Request, transfer: Transferable[] = []): Promise<Response> {
    window.clearTimeout(this.stopTimer);
    const worker = (this.worker ??= this.start());
    const question: Question<Request> = { number: this.nextNumber++, request };

    return new Promise((resolve, reject) => {
      const timer = window.setTimeout(
        () => this.stop("The device doesn't answer"),
        this.options.patience,
      );
      this.waiting.set(question.number, (response) => {
        window.clearTimeout(timer);
        this.waiting.delete(question.number);

        if (this.worker && this.waiting.size === 0) {
          this.stopTimer = window.setTimeout(
            () => this.stop(),
            this.options.keepReady,
          );
        }

        if (response instanceof Error) {
          reject(response);
        } else {
          resolve(response);
        }
      });
      worker.postMessage(question, transfer);
    });
  }

  /** Free the memory. */
  stop(message = "It was stopped"): void {
    window.clearTimeout(this.stopTimer);
    this.worker?.terminate();
    this.worker = null;
    this.options.onStop?.();
    [...this.waiting.values()].forEach((settle) => settle(new Error(message)));
  }

  private start(): Worker {
    const worker = this.options.start();
    worker.onmessage = ({ data }: MessageEvent<Answer<Response>>) =>
      this.waiting.get(data.number)?.(
        "error" in data ? new Error(data.error) : data.response,
      );
    worker.onerror = ({ message }) => this.stop(message);
    return worker;
  }
}

/**
 * The other end, for the worker. It answers one question after the other, since the
 * runtimes of models can only do one run at a time.
 */
export function answerQuestions<Request, Response>(
  respond: (request: Request) => Promise<Response>,
): void {
  let queue: Promise<void> = Promise.resolve();

  // The runtime may import the worker's file once it's built, and Safari then runs it
  // again
  self.onmessage ??= ({ data }: MessageEvent<Question<Request>>) => {
    const { number, request } = data;
    queue = queue.then(async () => {
      let answer: Answer<Response>;

      try {
        answer = { number, response: await respond(request) };
      } catch (error) {
        answer = { number, error: describeError(error) };
      }

      self.postMessage(answer);
    });
  };
}
