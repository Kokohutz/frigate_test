/** Why older recordings can't move to a folder. */
export type DiskProblem =
  | "unset"
  | "invalid"
  | "own_folder"
  | "not_found"
  | "in_container"
  | "in_memory"
  | "same_disk"
  | "read_only"
  | "not_allowed"
  | "missing"
  | "foreign"
  | "not_answering"
  | "failed";

/** The size of a disk and what's left of it, in MiB. */
export type DiskSpace = {
  total: number;
  used: number;
  free: number;
  /** The file system. */
  kind: string;
};

/** The recordings on a disk. */
export type DiskContents = {
  count: number;
  /** In MiB. */
  size: number;
  /** When the first and the last of them begin, in seconds since 1970. */
  oldest: number | null;
  newest: number | null;
};

export type SecondDiskStatus = {
  enabled: boolean;
  /** Its folder, also if nothing moves there any more. Empty if there is none. */
  path: string;
  /** Whether the server has looked at this folder already. */
  is_checked: boolean;
  problem: DiskProblem | null;
  /** What the system says about the problem. */
  detail: string | null;
  /** Whether the folder would do, even if it isn't on the disk from before. */
  is_usable: boolean;
  /** Whether there are recordings on it that can't be reached. */
  is_lost: boolean;
  /** Whether there was no room left on it the last time. */
  is_full: boolean;
  /** So the oldest recordings are deleted before their time. */
  are_both_full: boolean;
  first: DiskContents & { space: DiskSpace };
  second: (DiskContents & { space: DiskSpace | null }) | null;
  /** What's old enough to move. */
  due: { count: number; size: number };
  /** What moves at the moment. */
  run: {
    /** Whether some of them move earlier, because the first disk gets full. */
    is_early: boolean;
    size: number;
    moved: number;
    moved_size: number;
  } | null;
  /** What moved the last time. */
  last: { time: number; moved: number; moved_size: number } | null;
  /** When recordings move the next time, if that's only once a day. */
  next: number | null;
};

/** A folder where another disk is mounted. */
export type FoundDisk = { path: string; space: DiskSpace };

export type FolderCheck = {
  problem: DiskProblem | null;
  detail: string | null;
  space: DiskSpace | null;
};
