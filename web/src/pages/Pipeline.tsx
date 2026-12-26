import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import PipelineView from "@/views/pipeline/PipelineView";

export default function Pipeline() {
  const { t } = useTranslation(["views/pipeline"]);

  useEffect(() => {
    document.title = t("documentTitle");
  }, [t]);

  return <PipelineView />;
}
