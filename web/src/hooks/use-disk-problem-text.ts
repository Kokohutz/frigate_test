import { useCallback } from "react";
import { useTranslation } from "react-i18next";
import { DiskProblem } from "@/types/secondDisk";

type ProblemText = {
  /** What's wrong. */
  title: string;
  /** What that means, and what helps. */
  help: string;
};

/** Returns a function that says what speaks against a folder. */
export function useDiskProblemText() {
  const { t } = useTranslation(["views/settings"]);

  return useCallback(
    (problem: DiskProblem): ProblemText => {
      switch (problem) {
        case "unset":
          return {
            title: t("secondDisk.problem.unset.title"),
            help: t("secondDisk.problem.unset.help"),
          };
        case "invalid":
          return {
            title: t("secondDisk.problem.invalid.title"),
            help: t("secondDisk.problem.invalid.help"),
          };
        case "own_folder":
          return {
            title: t("secondDisk.problem.own_folder.title"),
            help: t("secondDisk.problem.own_folder.help"),
          };
        case "not_found":
          return {
            title: t("secondDisk.problem.not_found.title"),
            help: t("secondDisk.problem.not_found.help"),
          };
        case "in_container":
          return {
            title: t("secondDisk.problem.in_container.title"),
            help: t("secondDisk.problem.in_container.help"),
          };
        case "in_memory":
          return {
            title: t("secondDisk.problem.in_memory.title"),
            help: t("secondDisk.problem.in_memory.help"),
          };
        case "same_disk":
          return {
            title: t("secondDisk.problem.same_disk.title"),
            help: t("secondDisk.problem.same_disk.help"),
          };
        case "read_only":
          return {
            title: t("secondDisk.problem.read_only.title"),
            help: t("secondDisk.problem.read_only.help"),
          };
        case "not_allowed":
          return {
            title: t("secondDisk.problem.not_allowed.title"),
            help: t("secondDisk.problem.not_allowed.help"),
          };
        case "missing":
          return {
            title: t("secondDisk.problem.missing.title"),
            help: t("secondDisk.problem.missing.help"),
          };
        case "foreign":
          return {
            title: t("secondDisk.problem.foreign.title"),
            help: t("secondDisk.problem.foreign.help"),
          };
        case "not_answering":
          return {
            title: t("secondDisk.problem.not_answering.title"),
            help: t("secondDisk.problem.not_answering.help"),
          };
        case "failed":
          return {
            title: t("secondDisk.problem.failed.title"),
            help: t("secondDisk.problem.failed.help"),
          };
      }
    },
    [t],
  );
}
