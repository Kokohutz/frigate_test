/** How far recognizing sounds in recordings has got, see frigate/api/sounds.py. */
export type SoundsState = {
  /** Whether any camera listens for something that it takes a model to recognize. */
  enabled: boolean;
  /** Whether the server has that model. */
  available: boolean;
  /** How many recordings nobody has listened to yet, although somebody should. */
  waiting: number;
  /** The pages that listen to recordings at the moment. */
  active: string[];
  /** How many recordings are at Modal. */
  lent: number;
  /** Whether each camera sends sound, null as long as nobody knows. */
  microphones: Record<string, boolean | null>;
};
