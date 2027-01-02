/** How far the server has got with pictures that words can find. */
export type PictureSearchState = {
  /** Whether it's on. */
  enabled: boolean;
  /** Whether this installation has the models for it. */
  available: boolean;
  /** How many pictures nobody has looked at yet. */
  waiting: number;
  /** How many can be found. */
  done: number;
  /** The open pages that are looking at them. */
  active: string[];
  /** How many of them a GPU at Modal is looking at. */
  lent: number;
};
