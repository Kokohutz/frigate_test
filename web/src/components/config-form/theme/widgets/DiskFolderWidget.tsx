// Disk Folder Widget - a folder on another disk, which is checked while it's typed
import type { WidgetProps } from "@rjsf/utils";
import axios from "axios";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import useSWR from "swr";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useDiskProblemText } from "@/hooks/use-disk-problem-text";
import type { ConfigFormContext } from "@/types/configForm";
import type { FolderCheck, FoundDisk } from "@/types/secondDisk";
import { getShortUnitSize } from "@/utils/storageUtil";
import { getSizedFieldClassName } from "../utils";
import { CheckResult } from "./CheckResult";

/** How long to wait for the next letter. */
const PAUSE = 400;

export function DiskFolderWidget({
  id,
  value,
  disabled,
  readonly,
  onChange,
  onBlur,
  onFocus,
  schema,
  options,
  registry,
}: WidgetProps) {
  const { t } = useTranslation(["views/settings"]);
  const formContext = registry?.formContext as ConfigFormContext | undefined;
  const path: string = value ?? "";
  // how that one is doing is shown with both disks
  const isSaved = path === (formContext?.fullConfig?.second_disk?.path ?? "");
  const { data: disks } = useSWR<FoundDisk[]>("second_disk/disks");
  const others = disks?.filter((disk) => disk.path !== path) ?? [];

  return (
    <div className="flex flex-col gap-2">
      <Input
        id={id}
        className={getSizedFieldClassName(options, "md")}
        type="text"
        value={path}
        disabled={disabled || readonly}
        placeholder="/media/second_disk"
        spellCheck={false}
        autoCapitalize="none"
        autoComplete="off"
        onChange={({ target }) => onChange(target.value)}
        onBlur={({ target }) => onBlur(id, target.value)}
        onFocus={({ target }) => onFocus(id, target.value)}
        aria-label={schema.title}
      />
      <div role="status" className="empty:hidden">
        {path && !isSaved && <Answer path={path} />}
      </div>
      {path && others.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <span className="text-muted-foreground">
            {t("secondDisk.alsoFound", { count: others.length })}
          </span>
          {others.map((disk) => (
            <Button
              key={disk.path}
              type="button"
              size="sm"
              variant="outline"
              className="h-7 max-w-full px-2 text-xs"
              disabled={disabled || readonly}
              onClick={() => onChange(disk.path)}
            >
              <span className="truncate" translate="no">
                {disk.path}
              </span>
            </Button>
          ))}
        </div>
      )}
    </div>
  );
}

/** Whether older recordings could move to this folder. */
function Answer({ path }: { path: string }) {
  const { t, i18n } = useTranslation(["views/settings"]);
  const getText = useDiskProblemText();
  const [settled, setSettled] = useState("");
  const { data, error } = useSWR<FolderCheck>(
    settled ? ["second_disk/check", settled] : null,
    async ([url, path]: [string, string]) =>
      (await axios.post<FolderCheck>(url, { path })).data,
    { revalidateOnFocus: false },
  );

  useEffect(() => {
    const timeout = setTimeout(() => setSettled(path), PAUSE);
    return () => clearTimeout(timeout);
  }, [path]);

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
