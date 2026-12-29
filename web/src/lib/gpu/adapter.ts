/** Opens the GPU for whatever wants to calculate on it, or says exactly why not. */

export type AccessFailure =
  /** The browser can't use GPUs for this at all, or not on this page. */
  | "no-webgpu"
  /** It can, but offers none. */
  | "no-gpu"
  /** It only offers one that the CPU simulates, which is slower than the CPU alone. */
  | "software";

/** Workers recognize it by what it has, since they may have a second copy of the class. */
export class AccessError extends Error {
  constructor(
    readonly failure: AccessFailure,
    message: string,
  ) {
    super(message);
  }
}

export const POWER_PREFERENCE = "high-performance";

/** @param allowSoftware Also take one that's only simulated, for tests */
export async function openAdapter(allowSoftware: boolean): Promise<GPUAdapter> {
  if (!navigator.gpu) {
    throw new AccessError("no-webgpu", "navigator.gpu doesn't exist");
  }

  const adapter = await navigator.gpu.requestAdapter({
    powerPreference: POWER_PREFERENCE,
  });

  if (!adapter) {
    throw new AccessError(
      "no-gpu",
      "navigator.gpu.requestAdapter() returned null",
    );
  }

  const { vendor, architecture, description, isFallbackAdapter } = adapter.info;

  if ((isFallbackAdapter || architecture === "swiftshader") && !allowSoftware) {
    const name = [vendor, architecture, description].filter(Boolean).join(" ");
    throw new AccessError(
      "software",
      `navigator.gpu.requestAdapter() only returned a simulated GPU: ${name}`,
    );
  }

  return adapter;
}
