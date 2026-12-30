/**
 * Wait for something that others tell.
 *
 * @param start Returns how to stop waiting, which happens if it's aborted
 */
export function waitFor<T>(
  signal: AbortSignal,
  start: (resolve: (value: T) => void) => () => void,
): Promise<T> {
  return new Promise((resolve, reject) => {
    signal.throwIfAborted();
    let stop = () => {};
    const abort = () => {
      reject(signal.reason);
      stop();
    };
    signal.addEventListener("abort", abort, { once: true });
    stop = start((value) => {
      signal.removeEventListener("abort", abort);
      resolve(value);
    });
  });
}
