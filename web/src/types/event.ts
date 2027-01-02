import type { Looks } from "@/lib/looks";
import { Unusual } from "@/lib/unusual";

export interface Event {
  id: string;
  label: string;
  sub_label?: string;
  camera: string;
  start_time: number;
  end_time?: number;
  false_positive: boolean;
  zones: string[];
  thumbnail: string;
  has_clip: boolean;
  has_snapshot: boolean;
  plus_id?: string;
  model_hash?: string;
  data: {
    top_score: number;
    score: number;
    sub_label_score?: number;
    region: number[];
    box: number[];
    area: number;
    ratio: number;
    type: "object" | "audio" | "manual";
    recognized_license_plate?: string;
    path_data: [number[], number][];
    /** Who had to find it, if the server's own detector didn't. */
    found_by?: "device" | "second_look" | "packages";
    /** Null or missing if nothing stood out. */
    unusual?: Unusual | null;
    /** What's certain about a vehicle or an animal. */
    looks?: Looks;
    // Allow arbitrary keys for attributes (e.g., model_name, model_name_score)
    [key: string]:
      | number
      | number[]
      | string
      | [number[], number][]
      | Unusual
      | Looks
      | null
      | undefined;
  };
}
