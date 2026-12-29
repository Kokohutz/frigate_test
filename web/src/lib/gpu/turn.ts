/** Lets everything that wants to start on the GPU do so one after the other. */

/** After this many milliseconds, whoever has the turn probably hangs. */
const PATIENCE = 60_000;

/**
 * Starting a model takes more memory than running it, and keeps the GPU from anything
 * else meanwhile. Several at once are too much for phones, whatever tab they're in.
 */
export async function takeTurn<T>(start: () => Promise<T>): Promise<T> {
  // only exists on pages with HTTPS, but so does WebGPU
  if (!navigator.locks) {
    return start();
  }

  let hasTurn = false;

  try {
    return await navigator.locks.request(
      "gpu-start",
      { signal: AbortSignal.timeout(PATIENCE) },
      () => {
        hasTurn = true;
        return start();
      },
    );
  } catch (error) {
    if (hasTurn) {
      throw error;
    }

    return start();
  }
}
