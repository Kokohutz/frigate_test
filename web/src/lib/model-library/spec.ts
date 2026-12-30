/** How to use a model from the library, as frigate/model_library/kinds.py finds out. */
import { Size } from "@/lib/browser-detection/sizes";

export type ModelFamily =
  | "yolo"
  | "yolo_v5"
  | "finished"
  | "finished_queries"
  | "scored_queries"
  | "queries"
  | "queries_softmax";

export type ModelSpec = Size & {
  family: ModelFamily;
  input: string;
  mean: number[];
  deviation: number[];
  /** How much a picture may be stretched to fill the input, 0 for any amount. */
  max_stretch: number;
  scores: string;
  boxes: string;
  /** What the makers call things, by their number. */
  labels: Record<string, string>;
  is_named: boolean;
};
