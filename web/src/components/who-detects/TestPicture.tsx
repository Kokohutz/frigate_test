import { useTranslation } from "react-i18next";
import { baseUrl } from "@/api/baseUrl";
import type { Detection } from "@/lib/browser-detection/boxes";

type TestPictureProps = {
  /** Who has found something, null as long as nobody has. */
  name: string | null;
  found: readonly Detection[];
};

/** What everybody is tested with, and what was found there. */
export default function TestPicture({ name, found }: TestPictureProps) {
  const { t } = useTranslation(["views/whoDetects"]);

  return (
    <section className="flex flex-col gap-2">
      <h3 className="text-base font-semibold">{t("picture.title")}</h3>
      <div className="relative aspect-square w-full max-w-80 overflow-hidden rounded-lg bg-secondary">
        <img
          src={`${baseUrl}api/browser_detection/test_picture`}
          alt={t("picture.alt")}
          className="size-full"
        />
        {found.map(({ box: [left, top, right, bottom], score }, index) => (
          <span
            // the same person by somebody else is another box
            key={`${name} ${index}`}
            aria-hidden
            className="absolute rounded-md border-2 border-selected shadow-[0_0_0_1px_rgba(0,0,0,0.6)] duration-200 animate-in fade-in zoom-in-95 motion-reduce:animate-none"
            style={{
              left: `${left * 100}%`,
              top: `${top * 100}%`,
              width: `${(right - left) * 100}%`,
              height: `${(bottom - top) * 100}%`,
            }}
          >
            <span className="absolute bottom-1 left-1 rounded bg-black/75 px-1.5 py-0.5 text-xs font-medium tabular-nums text-white">
              {Math.round(score * 100)}%
            </span>
          </span>
        ))}
      </div>
      <p className="max-w-80 text-pretty text-sm text-muted-foreground">
        {name ? t("picture.foundBy", { name }) : t("picture.nobody")}
      </p>
    </section>
  );
}
