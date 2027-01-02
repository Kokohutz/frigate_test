/** How far the server has got with noticing packages. */
export type PackagesState = {
  /** Whether it's on at a camera. */
  enabled: boolean;
  /** Whether this installation has the model for it. */
  available: boolean;
  /** How many visits nobody has checked yet. */
  waiting: number;
  /** The open pages that are checking them. */
  active: string[];
  /** How many visits a GPU at Modal is checking. */
  lent: number;
};
