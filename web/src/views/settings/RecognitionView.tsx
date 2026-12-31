import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import RecognitionPanel from "@/components/people/RecognitionPanel";
import SettingsPage, {
  SettingsGroup,
} from "@/components/settings/SettingsPage";
import { Button } from "@/components/ui/button";

/** Whether people get their names by themselves. Who they are is on their own page. */
export default function RecognitionView() {
  const { t } = useTranslation(["views/people"]);

  useEffect(() => {
    document.title = t("recognition.documentTitle");
  }, [t]);

  return (
    <SettingsPage
      title={t("recognition.settingsTitle")}
      actions={
        <Button asChild size="sm">
          <Link to="/people">{t("recognition.toPeople")}</Link>
        </Button>
      }
    >
      <SettingsGroup className="max-w-2xl">
        <RecognitionPanel />
      </SettingsGroup>
    </SettingsPage>
  );
}
