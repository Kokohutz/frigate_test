import { CrashWatch } from "@/lib/gpu/crashWatch";

/** Tells whether the page has crashed while a model from the library ran on the GPU. */
export const libraryWatch = new CrashWatch("library");
