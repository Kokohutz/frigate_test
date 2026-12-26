import { useContext } from "react";
import { useTranslation } from "react-i18next";
import { LuCheck } from "react-icons/lu";
import useSWR from "swr";
import CopyableCode from "@/components/CopyableCode";
import { LiveFormDataContext } from "@/components/config-form/LiveFormDataContext";
import TwoDisks from "@/components/second-disk/TwoDisks";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { FoundDisk } from "@/types/secondDisk";
import { getShortUnitSize } from "@/utils/storageUtil";
import type { SectionRendererProps } from "./registry";

/** Both disks, or how to get a second one. */
export default function SecondDisk({ formContext }: SectionRendererProps) {
  const formData = useContext(LiveFormDataContext);
  const onChange = formContext?.onFormDataChange;

  return (
    <div className="max-w-5xl pb-2">
      <TwoDisks>
        <AddDisk
          chosen={formData?.path}
          onChoose={(path) => onChange?.({ ...formData, enabled: true, path })}
        />
      </TwoDisks>
    </div>
  );
}

type AddDiskProps = {
  /** The path in the form, which isn't saved yet. */
  chosen: unknown;
  onChoose: (path: string) => void;
};

/** The disks that Frigate has found, or how to connect one. */
function AddDisk({ chosen, onChoose }: AddDiskProps) {
  const { t } = useTranslation(["views/settings"]);
  const { data: disks, error } = useSWR<FoundDisk[]>("second_disk/disks");

  if (!disks && !error) {
    return <Skeleton className="h-24 w-full rounded-lg" />;
  }

  if (!disks?.length) {
    return (
      <ol className="flex max-w-prose list-decimal flex-col gap-3 pl-5 marker:text-muted-foreground">
        <li className="text-pretty">{t("secondDisk.add.connect")}</li>
        <li>
          <span className="text-pretty">{t("secondDisk.add.volume")}</span>
          <CopyableCode
            className="mt-2"
            code="- /mnt/disk2:/media/second_disk"
            label={t("secondDisk.add.volumeLabel")}
          />
        </li>
        <li className="text-pretty">{t("secondDisk.add.restart")}</li>
      </ol>
    );
  }

  return (
    <div className="flex flex-col gap-3">
      <p>{t("secondDisk.found", { count: disks.length })}</p>
      <ul className="flex flex-col gap-3">
        {disks.map((disk) => (
          <FoundDiskItem
            key={disk.path}
            disk={disk}
            isChosen={disk.path === chosen}
            onChoose={() => onChoose(disk.path)}
          />
        ))}
      </ul>
    </div>
  );
}

type FoundDiskItemProps = {
  disk: FoundDisk;
  isChosen: boolean;
  onChoose: () => void;
};

function FoundDiskItem({ disk, isChosen, onChoose }: FoundDiskItemProps) {
  const { t, i18n } = useTranslation(["views/settings"]);
  const format = (size: number) => getShortUnitSize(size, i18n.language);

  return (
    <li className="flex items-center justify-between gap-3">
      <div className="min-w-0">
        <p className="truncate" title={disk.path} translate="no">
          {disk.path}
        </p>
        <p className="text-xs tabular-nums text-muted-foreground">
          {isChosen
            ? t("secondDisk.chosen")
            : t("secondDisk.freeOf", {
                size: format(disk.space.free),
                total: format(disk.space.total),
              })}
        </p>
      </div>
      <Button
        type="button"
        size="sm"
        variant={isChosen ? "outline" : "select"}
        className="shrink-0"
        aria-pressed={isChosen}
        onClick={onChoose}
      >
        {isChosen && <LuCheck aria-hidden className="mr-2 size-4" />}
        {isChosen ? t("secondDisk.isChosen") : t("secondDisk.use")}
      </Button>
    </li>
  );
}
