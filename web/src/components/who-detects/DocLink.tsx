import { useTranslation } from "react-i18next";
import { LuExternalLink } from "react-icons/lu";
import { Link } from "react-router-dom";
import { useDocDomain } from "@/hooks/use-doc-domain";

/** Leads to what the documentation says about something on this page. */
export default function DocLink({ path }: { path: string }) {
  const { t } = useTranslation(["common"]);
  const { getLocaleDocUrl } = useDocDomain();

  return (
    <Link
      to={getLocaleDocUrl(path)}
      target="_blank"
      rel="noopener noreferrer"
      className="inline-flex items-center gap-2 text-sm text-primary-variant"
    >
      {t("readTheDocumentation")}
      <LuExternalLink aria-hidden className="size-3" />
    </Link>
  );
}
