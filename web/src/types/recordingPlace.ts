import { DiskContents, DiskProblem, DiskSpace, FoundDisk } from "./secondDisk";

/** A folder with recordings. */
export type RecordingPlace = DiskContents & {
  path: string;
  /** Whether its disk isn't connected. */
  is_away: boolean;
  space: DiskSpace | null;
};

export type RecordingPlaces = {
  /** Where recordings go until Frigate starts again. */
  path: string;
  standard_path: string;
  /** Where somebody wants them to go. */
  chosen: string;
  needs_restart: boolean;
  /** Why recordings can't go to the folder that was chosen. */
  problem: DiskProblem | null;
  detail: string | null;
  /** The current one comes first. */
  places: RecordingPlace[];
  /** Other disks that are there. */
  disks: FoundDisk[];
};
