import axios from "axios";
import { useCallback, useRef, useState } from "react";
import type {
  FoundModel,
  ModelProblem,
  ModelSite,
  Refusal,
} from "@/types/modelLibrary";

type Answer =
  { success: true; models: FoundModel[]; has_more: boolean } | Refusal;

export type Search = {
  site: ModelSite;
  words: string;
  isBusy: boolean;
  models: FoundModel[];
  hasMore: boolean;
  problem: ModelProblem | null;
  detail: string;
};

/** Looks for models on a site, one page after the other. */
export function useModelSearch() {
  const [search, setSearch] = useState<Search | null>(null);
  const current = useRef<AbortController | null>(null);
  const page = useRef(0);

  const ask = useCallback(
    async (site: ModelSite, words: string, former: FoundModel[]) => {
      current.current?.abort();
      const controller = new AbortController();
      current.current = controller;
      const start: Search = {
        site,
        words,
        isBusy: true,
        models: former,
        hasMore: false,
        problem: null,
        detail: "",
      };
      setSearch(start);

      const answer = await axios
        .get<Answer>("model_library/search", {
          params: { hub: site, words, page: page.current },
          signal: controller.signal,
        })
        .then(({ data }) => data)
        .catch<Refusal>(() => ({
          success: false,
          problem: "unknown",
          detail: "",
        }));

      if (controller.signal.aborted) {
        return;
      }

      if (!answer.success) {
        // the same page can be asked for again
        page.current = Math.max(0, page.current - 1);
        setSearch({ ...start, isBusy: false, ...answer });
        return;
      }

      // the order may have changed meanwhile
      const ids = new Set(former.map(({ id }) => id));
      setSearch({
        ...start,
        isBusy: false,
        models: [...former, ...answer.models.filter(({ id }) => !ids.has(id))],
        hasMore: answer.has_more,
      });
    },
    [],
  );

  const start = useCallback(
    (site: ModelSite, words: string) => {
      page.current = 0;
      return ask(site, words, []);
    },
    [ask],
  );

  const showMore = useCallback(() => {
    if (search) {
      page.current++;
      void ask(search.site, search.words, search.models);
    }
  }, [ask, search]);

  return { search, start, showMore };
}
