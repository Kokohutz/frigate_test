/** Finds out what keeps the browser from calculating on the GPU, and what helps. */
import { AccessFailure } from "./adapter";

export type GpuTrouble = {
  reason:
    | AccessFailure
    /** The model could not be downloaded or started. */
    | "load"
    /** The GPU calculates wrong results. */
    | "wrong"
    | "too-slow"
    /** It was there, but is gone, for example because its driver was restarted. */
    | "lost";
  /** The words of the browser. */
  message: string;
};

/** What has to be done about it. */
export type GpuAdvice =
  /** Open the page with https. */
  | "https"
  /** Browsers based on Chromium leave most GPUs alone on Linux. */
  | "linux"
  | "firefox-linux"
  /** The browser doesn't use the GPU for anything. */
  | "acceleration"
  /** Get a newer browser. */
  | "update"
  /** Get a newer driver. */
  | "driver";

export type Surroundings = {
  isSecure: boolean;
  isLinux: boolean;
  isChromium: boolean;
  isFirefox: boolean;
  /** The GPU that draws the page, null if the browser doesn't tell. */
  gpu: string | null;
  /** That's only the CPU, which draws everything itself. */
  isSimulated: boolean;
};

const SIMULATED = /swiftshader|llvmpipe|softpipe|software|basic render/i;

/**
 * The name in a text like "ANGLE (NVIDIA Corporation, NVIDIA GeForce RTX 2070
 * SUPER/PCIe/SSE2, OpenGL 4.5.0)", in which each browser packs it differently.
 */
export function gpuNameOf(renderer: string): string | null {
  const parts = /^ANGLE \((.*)\)$/.exec(renderer.trim())?.[1].split(", ");
  const name = (parts ? (parts[1] ?? parts[0]) : renderer)
    .replace(/^ANGLE Metal Renderer: /, "")
    .replace(/^Vulkan [\d.]+ \((.*)\)$/, "$1")
    .replace(/\/PCIe.*$/, "")
    .replace(/ \(0x[\da-f]+\)?.*$/i, "")
    .replace(/ Direct3D.*$/, "")
    .replace(/, or similar$/, "")
    .trim();
  return name || null;
}

/** @returns Null if the browser doesn't tell */
function rendererOf(context: WebGL2RenderingContext): string | null {
  const info = context.getExtension("WEBGL_debug_renderer_info");
  const renderer: unknown = context.getParameter(
    info ? info.UNMASKED_RENDERER_WEBGL : context.RENDERER,
  );
  return typeof renderer === "string" ? renderer : null;
}

/** Whether that's only the CPU, which draws everything itself. */
export const isSimulated = (context: WebGL2RenderingContext): boolean =>
  SIMULATED.test(rendererOf(context) ?? "");

/** What draws the page, according to WebGL, which sees GPUs that WebGPU doesn't. */
function readRenderer(): string | null {
  const context = document.createElement("canvas").getContext("webgl2");

  if (!context) {
    return null;
  }

  const renderer = rendererOf(context);
  // browsers only have room for a few
  context.getExtension("WEBGL_lose_context")?.loseContext();
  return renderer;
}

let surroundings: Surroundings | null = null;

export function lookAround(): Surroundings {
  if (!surroundings) {
    const { userAgent } = navigator;
    const renderer = readRenderer();
    const isSimulated = renderer !== null && SIMULATED.test(renderer);
    surroundings = {
      isSecure: window.isSecureContext,
      isLinux: /Linux/.test(userAgent) && !/Android/.test(userAgent),
      isChromium: /Chrome\//.test(userAgent),
      isFirefox: /Firefox\//.test(userAgent),
      gpu: renderer && !isSimulated ? gpuNameOf(renderer) : null,
      isSimulated: isSimulated || renderer === null,
    };
  }

  return surroundings;
}

/** @returns Null if nothing but another try can help */
export function adviceFor(
  { reason }: GpuTrouble,
  { isSecure, isLinux, isChromium, isFirefox, isSimulated }: Surroundings,
): GpuAdvice | null {
  switch (reason) {
    case "no-webgpu":
      return !isSecure
        ? "https"
        : isFirefox && isLinux
          ? "firefox-linux"
          : "update";
    case "no-gpu":
    case "software":
      return isSimulated
        ? "acceleration"
        : isLinux && isChromium
          ? "linux"
          : "driver";
    case "wrong":
    case "load":
    case "lost":
      return "driver";
    default:
      return null;
  }
}

/** Everything that somebody who wants to help would ask for. */
export function reportOf(trouble: GpuTrouble): string {
  const { gpu, isSimulated, isSecure } = lookAround();
  return [
    `Reason: ${trouble.reason}`,
    `Message: ${trouble.message}`,
    `GPU that draws the page: ${gpu ?? (isSimulated ? "none" : "unknown")}`,
    `Secure page: ${isSecure ? "yes" : "no"}`,
    `Browser: ${navigator.userAgent}`,
  ].join("\n");
}
