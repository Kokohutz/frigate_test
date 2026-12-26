import { AUTOMATIC_CLIPS, Export, ExportCase } from "@/types/export";

export function isCaseDownloadReady(
  exports: Export[],
  hasPendingJobs: boolean,
): boolean {
  return (
    exports.length > 0 &&
    !hasPendingJobs &&
    !exports.some((exp) => exp.in_progress)
  );
}

/** Whether Frigate has saved it by a rule, and deletes it by itself. */
export function isAutomaticClip(exp: Export): boolean {
  return (exp.export_case ?? exp.export_case_id) === AUTOMATIC_CLIPS;
}

/**
 * The name that the server gave to an automatic clip, without the time at its
 * end (frigate/assistants/clip_saver.py): "Person at Front Door, Dec 26 09:32".
 */
export function getNameWithoutTime(name: string): string {
  return name.replace(/, [A-Z][a-z]{2} \d{2} \d{1,2}:\d{2}( [AP]M)?$/, "");
}

/** The cases that people can put exports into, by name. */
export function getOwnCases(cases: ExportCase[] | undefined): ExportCase[] {
  return (cases ?? [])
    .filter((exportCase) => exportCase.id !== AUTOMATIC_CLIPS)
    .sort((a, b) => a.name.localeCompare(b.name));
}
