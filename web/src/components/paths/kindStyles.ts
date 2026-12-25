import { Kind } from "@/lib/paths/kinds";

/** The colors of the lines, for marks on the page. */
export const KIND_BACKGROUND: Record<Kind, string> = {
  people: "bg-[#257de0] dark:bg-[#338ced]",
  vehicles: "bg-[#f47230] dark:bg-[#e76624]",
  animals: "bg-[#00b894] dark:bg-[#00a888]",
  others: "bg-[#8a8f98]",
};

export const KIND_TEXT: Record<Kind, string> = {
  people: "text-[#257de0] dark:text-[#338ced]",
  vehicles: "text-[#f47230] dark:text-[#e76624]",
  animals: "text-[#00b894] dark:text-[#00a888]",
  others: "text-[#8a8f98]",
};
