import { useTranslation } from "react-i18next";
import Helpers from "@/components/detection/Helpers";
import { usePlateReaders } from "@/hooks/use-plates";
import type { PlatesState } from "@/types/plates";

/** How many vehicles still wait, and who reads their plates. */
export default function PlatesProgress({ state }: { state: PlatesState }) {
  const { t } = useTranslation(["views/plates"]);
  const readers = usePlateReaders(state);

  if (state.waiting === 0) {
    return (
      <p className="text-sm text-muted-foreground">{t("progress.done")}</p>
    );
  }

  return (
    <div className="flex flex-col gap-2 text-sm">
      <p className="tabular-nums">
        {t("progress.waiting", { count: state.waiting })}
      </p>
      <Helpers {...readers} />
    </div>
  );
}
