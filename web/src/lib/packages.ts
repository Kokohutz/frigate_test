import type { FrigateConfig } from "@/types/frigateConfig";

/** What somebody has done with a package or a bag, as in frigate/parcels/kinds.py. */
export const PACKAGES = ["package_left", "package_taken"];

/** Packages are something that has happened, and nothing that comes back. */
export function canHaveName(label: string): boolean {
  return !PACKAGES.includes(label);
}

/** Whether any camera should notice that. */
export function noticesPackages(config: FrigateConfig | undefined): boolean {
  return Object.values(config?.cameras ?? {}).some(
    ({ packages }) => packages?.enabled,
  );
}
