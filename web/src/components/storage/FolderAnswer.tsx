import axios from "axios";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import useSWR from "swr";
import { CheckResult } from "@/components/config-form/theme/widgets/CheckResult";
import { useDiskProblemText } from "@/hooks/use-disk-problem-text";
import type { FolderCheck } from "@/types/secondDisk";
import { getShortUnitSize } from "@/utils/storageUtil";

/** How long to wait for the next letter. */
const PAUSE = 400;

type FolderAnswerProps = {
  /** Who is asked: it's not the same for new and for older recordings. */
  url: "second_disk/check" | "recording_place/check";
  path: string;
  /** Gets the folder once it's known to be a good one, and null until then. */
  onGood?: (path: string | null) => void;
};

/** Whether recordings could go to a folder, which is asked while it's typed. */
export default function FolderAnswer({ url, path, onGood }: FolderAnswerProps) {
  const { t, i18n } = useTranslation(["views/settings"]);
  const getText = useDiskProblemText(url === "recording_place/check");
  const [settled, setSettled] = useState("");
  const { data, error } = useSWR<FolderCheck>(
    settled ? [url, settled] : null,
    async ([url, path]: [string, string]) =>
      (await axios.post<FolderCheck>(url, { path })).data,
    { revalidateOnFocus: false },
  );

  useEffect(() => {
    const timeout = setTimeout(() => setSettled(path), PAUSE);
    return () => clearTimeout(timeout);
  }, [path]);

  const isGood = settled === path && !!data && !data.problem;

  useEffect(() => {
    onGood?.(isGood ? path : null);
  }, [onGood, isGood, path]);

  if (settled !== path || (!data && !error)) {
    return (
      <p className="text-sm text-muted-foreground">
        {t("secondDisk.checking")}
      </p>
    );
  }

  if (!data) {
    return (
      <CheckResult isGood={false}>{t("secondDisk.checkFailed")}</CheckResult>
    );
  }

  if (data.problem) {
    const { title, help } = getText(data.problem);

    return (
      <CheckResult isGood={false} details={data.detail ?? undefined}>
        {t("secondDisk.checked.bad", { title, help })}
      </CheckResult>
    );
  }

  const format = (size?: number) => getShortUnitSize(size ?? 0, i18n.language);

  return (
    <CheckResult isGood>
      {t("secondDisk.checked.good", {
        size: format(data.space?.free),
        total: format(data.space?.total),
      })}
    </CheckResult>
  );
}
