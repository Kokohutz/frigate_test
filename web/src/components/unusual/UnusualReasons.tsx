import { uniqBy } from "lodash";
import { useUnusualText } from "@/hooks/use-unusual-text";
import { UnusualObject } from "@/lib/unusual";
import { getTranslatedLabel } from "@/utils/i18n";

/** Explains everything that's unusual about a review item. */
export default function UnusualReasons({
  unusual,
}: {
  unusual: UnusualObject[];
}) {
  const { reasonText, whyText } = useUnusualText();

  return (
    <ul className="flex max-w-64 flex-col gap-2">
      {/* two people at night have the same reason */}
      {uniqBy(unusual, ({ label, reason }) => `${label} ${reason}`).map(
        (one) => (
          <li key={one.id}>
            <div className="font-medium">
              <span className="smart-capitalize">
                {getTranslatedLabel(one.label)}
              </span>
              {" · "}
              {reasonText(one.reason)}
            </div>
            <div className="text-pretty">{whyText(one)}</div>
          </li>
        ),
      )}
    </ul>
  );
}
