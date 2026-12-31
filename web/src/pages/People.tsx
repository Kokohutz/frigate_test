import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import { IoMdArrowRoundBack } from "react-icons/io";
import { LuCircleHelp } from "react-icons/lu";
import { useNavigate, useSearchParams } from "react-router-dom";
import RecognitionButton from "@/components/people/RecognitionButton";
import { Button } from "@/components/ui/button";
import Heading from "@/components/ui/heading";
import { Toaster } from "@/components/ui/sonner";
import { useDocDomain } from "@/hooks/use-doc-domain";
import { readGroup, readIsRecognized, readPerson } from "@/lib/people";
import PeopleView from "@/views/people/PeopleView";

/** Who was seen by the cameras, and what they are called. */
export default function People() {
  const { t } = useTranslation(["views/people", "common"]);
  const navigate = useNavigate();
  const { getLocaleDocUrl } = useDocDomain();
  const [address] = useSearchParams();

  useEffect(() => {
    document.title = t("documentTitle");
  }, [t]);

  return (
    <div className="flex size-full flex-col px-2 pb-2">
      <Toaster position="top-center" closeButton={true} />
      <div className="flex h-12 shrink-0 items-center gap-2">
        {window.history.state?.idx > 0 && (
          <Button
            className="flex items-center gap-2.5 rounded-lg"
            aria-label={t("label.back", { ns: "common" })}
            size="sm"
            onClick={() => navigate(-1)}
          >
            <IoMdArrowRoundBack className="size-5 text-secondary-foreground" />
          </Button>
        )}
        <Heading as="h3" className="my-0">
          {t("title")}
        </Heading>
        <div className="ml-auto flex items-center gap-1">
          <RecognitionButton />
          <Button
            asChild
            variant="ghost"
            size="icon"
            className="size-9 text-muted-foreground"
          >
            <a
              href={getLocaleDocUrl("usage/people")}
              target="_blank"
              rel="noreferrer"
              aria-label={t("guide")}
              title={t("guide")}
            >
              <LuCircleHelp className="size-4" />
            </a>
          </Button>
        </div>
      </div>
      <PeopleView
        who={readPerson(address)}
        suggestedId={readGroup(address)}
        isChecking={readIsRecognized(address)}
      />
    </div>
  );
}
