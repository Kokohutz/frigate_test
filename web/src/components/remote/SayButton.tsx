import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  LuHeadphones,
  LuListPlus,
  LuSpeech,
  LuSquare,
  LuTrash2,
  LuVolume2,
} from "react-icons/lu";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import ToggleChips from "@/components/input/ToggleChips";
import PlatformAwareDialog from "@/components/overlay/dialog/PlatformAwareDialog";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { useIsAdmin } from "@/hooks/use-is-admin";
import type { Say } from "@/hooks/use-say";
import { useSentences } from "@/hooks/use-sentences";
import { cn } from "@/lib/utils";

/** As many letters as the server keeps. */
const LONGEST_SENTENCE = 300;
const VOICES = ["edith", "iris", "otis", "danny"] as const;

type SayButtonProps = { className?: string; say: Say; disabled: boolean };

/** Opens what lets somebody type a sentence that the camera says. */
export default function SayButton({
  className,
  say,
  disabled,
}: SayButtonProps) {
  const { t } = useTranslation(["views/live"]);
  const [isOpen, setIsOpen] = useState(false);
  const isSaying = say.status !== "off" && !say.isHere;
  const label = t(isSaying ? "remote.say.saying" : "remote.say.label");

  return (
    <PlatformAwareDialog
      open={isOpen && !disabled}
      onOpenChange={setIsOpen}
      contentClassName="w-96 max-w-full overflow-y-auto p-4 max-md:w-full"
      trigger={
        <button
          type="button"
          className={cn(
            "flex size-12 shrink-0 items-center justify-center rounded-full outline-none transition-colors duration-150 focus-visible:ring-2 focus-visible:ring-selected disabled:opacity-50",
            isSaying
              ? "bg-selected text-white"
              : "bg-secondary text-primary hover:bg-secondary-highlight",
            className,
          )}
          aria-label={label}
          title={label}
          disabled={disabled}
        >
          <LuSpeech className="size-5" />
        </button>
      }
      content={<SayPanel say={say} />}
    />
  );
}

function SayPanel({ say }: { say: Say }) {
  const { t } = useTranslation(["views/live"]);
  const isAdmin = useIsAdmin();
  const { voice, sentences, isFull, change } = useSentences();
  const [text, setText] = useState("");
  const [isEditing, setIsEditing] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const sentence = text.trim();
  const isBusy = say.status !== "off";
  const { stop, isHere } = say;

  // what's only for here has to end with what stops it
  useEffect(() => {
    if (isHere) {
      return stop;
    }
  }, [isHere, stop]);

  const save = async (changes: Parameters<typeof change>[0]) => {
    setIsSaving(true);
    const isSaved = await change(changes);
    setIsSaving(false);
    return isSaved;
  };

  return (
    <div className="flex flex-col gap-4" data-testid="say-panel">
      <form
        className="flex flex-col gap-2"
        onSubmit={(event) => {
          event.preventDefault();

          if (sentence) {
            say.say(sentence, voice, false);
          }
        }}
      >
        <label className="font-medium" htmlFor="say-text">
          {t("remote.say.title")}
        </label>
        <Textarea
          id="say-text"
          // large enough for iOS not to zoom in
          className="text-md min-h-16 resize-none md:text-sm"
          rows={2}
          maxLength={LONGEST_SENTENCE}
          placeholder={t("remote.say.placeholder")}
          value={text}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (
              event.key === "Enter" &&
              !event.shiftKey &&
              !event.nativeEvent.isComposing
            ) {
              event.preventDefault();
              event.currentTarget.form?.requestSubmit();
            }
          }}
        />
        <div className="flex flex-wrap gap-2">
          {isBusy ? (
            <Button
              key="stop"
              type="button"
              className="flex-1 gap-2"
              variant="destructive"
              onClick={stop}
            >
              <LuSquare className="size-4 fill-current" />
              {t("remote.say.stop")}
            </Button>
          ) : (
            <Button
              key="say"
              type="submit"
              className="flex-1 gap-2"
              variant="select"
              disabled={!sentence}
            >
              <LuSpeech className="size-4" />
              {t("remote.say.say")}
            </Button>
          )}
          <Button
            type="button"
            className="flex-1 gap-2"
            disabled={!sentence || isBusy}
            onClick={() => say.say(sentence, voice, true)}
          >
            <LuHeadphones className="size-4" />
            {t("remote.say.listen")}
          </Button>
        </div>
        <p
          className="flex min-h-5 items-center gap-2 text-sm text-muted-foreground"
          role="status"
        >
          {(say.status === "preparing" || say.status === "connecting") && (
            <ActivityIndicator className="shrink-0" size={16} />
          )}
          {say.status === "speaking" && (
            <LuVolume2 aria-hidden className="size-4 shrink-0 text-selected" />
          )}
          {!isBusy
            ? t("remote.say.hint")
            : say.status === "speaking" && isHere
              ? t("remote.say.status.here")
              : t(`remote.say.status.${say.status}`)}
        </p>
      </form>
      {(sentences.length > 0 || isAdmin) && (
        <div className="flex flex-col gap-1">
          <div className="flex min-h-9 items-center justify-between gap-2">
            <h3 className="text-sm font-medium">{t("remote.say.ready")}</h3>
            {isAdmin && (
              <Button
                variant="ghost"
                size="sm"
                aria-pressed={isEditing}
                onClick={() => setIsEditing(!isEditing)}
              >
                {t(isEditing ? "remote.say.done" : "remote.say.edit")}
              </Button>
            )}
          </div>
          {isEditing && (
            <div className="flex flex-col gap-2 pb-2">
              <p className="text-sm text-muted-foreground">
                {t("remote.say.voice")}
              </p>
              <ToggleChips
                isSingle
                label={t("remote.say.voice")}
                options={VOICES.map((value) => ({
                  value,
                  text: t(`remote.say.voices.${value}`),
                }))}
                chosen={VOICES.filter((name) => name === voice)}
                disabled={isSaving}
                onChange={([voice]) => {
                  // so that it's known what it sounds like
                  say.say(t("remote.say.sample"), voice, true);
                  void save({ voice });
                }}
              />
              <Button
                className="justify-start gap-2"
                variant="outline"
                size="sm"
                disabled={
                  isSaving ||
                  !sentence ||
                  isFull ||
                  sentences.includes(sentence)
                }
                onClick={async () => {
                  if (await save({ sentences: [sentence, ...sentences] })) {
                    setText("");
                  }
                }}
              >
                <LuListPlus className="size-4" />
                {t("remote.say.keep")}
              </Button>
            </div>
          )}
          <ul className={cn("flex flex-col", !isEditing && "-mx-2")}>
            {sentences.map((ready) =>
              isEditing ? (
                <li key={ready} className="flex items-center gap-1 text-sm">
                  <span className="min-w-0 flex-1 text-pretty break-words">
                    {ready}
                  </span>
                  <Button
                    className="-mr-2 size-11 shrink-0"
                    variant="ghost"
                    size="icon"
                    aria-label={t("remote.say.remove", { sentence: ready })}
                    disabled={isSaving}
                    onClick={() =>
                      save({
                        sentences: sentences.filter((other) => other !== ready),
                      })
                    }
                  >
                    <LuTrash2 className="size-4" />
                  </Button>
                </li>
              ) : (
                <li key={ready}>
                  <button
                    type="button"
                    className={cn(
                      "flex min-h-11 w-full items-center gap-3 rounded-md px-2 py-2 text-left text-sm outline-none transition-colors duration-150 hover:bg-secondary focus-visible:ring-2 focus-visible:ring-selected",
                      say.text === ready && !isHere && "bg-selected/15",
                    )}
                    onClick={() => say.say(ready, voice, false)}
                  >
                    <LuVolume2
                      aria-hidden
                      className="size-4 shrink-0 text-muted-foreground"
                    />
                    <span className="min-w-0 text-pretty break-words">
                      {ready}
                    </span>
                  </button>
                </li>
              ),
            )}
          </ul>
        </div>
      )}
    </div>
  );
}
