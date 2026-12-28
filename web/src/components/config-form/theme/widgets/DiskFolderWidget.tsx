// Disk Folder Widget - a folder on another disk, which is checked while it's typed
import type { WidgetProps } from "@rjsf/utils";
import { useTranslation } from "react-i18next";
import useSWR from "swr";
import FolderAnswer from "@/components/storage/FolderAnswer";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { ConfigFormContext } from "@/types/configForm";
import type { FoundDisk } from "@/types/secondDisk";
import { getSizedFieldClassName } from "../utils";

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
        {path && !isSaved && (
          <FolderAnswer url="second_disk/check" path={path} />
        )}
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
