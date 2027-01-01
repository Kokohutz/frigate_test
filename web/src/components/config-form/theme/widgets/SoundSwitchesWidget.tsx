// Sound Switches Widget - what to listen for, in groups and with icons
import type { WidgetProps } from "@rjsf/utils";
import { useTranslation } from "react-i18next";
import { Switch } from "@/components/ui/switch";
import { ALL_SOUNDS, isOftenMissed, SOUND_GROUPS } from "@/lib/sounds";
import { cn } from "@/lib/utils";
import { getTranslatedLabel } from "@/utils/i18n";
import { getIconForLabel } from "@/utils/iconUtil";

const GROUPS = Object.entries(SOUND_GROUPS) as [
  keyof typeof SOUND_GROUPS,
  readonly string[],
][];

export function SoundSwitchesWidget(props: WidgetProps) {
  const { id, value, disabled, readonly, onChange } = props;
  const { t } = useTranslation(["views/settings"]);
  const wanted = new Set<string>(Array.isArray(value) ? value : []);
  const isLocked = disabled || readonly;

  // always in the same order, so that turning something on again leaves no trace
  const change = (sound: string, isWanted: boolean) =>
    onChange(
      ALL_SOUNDS.filter((other) =>
        other === sound ? isWanted : wanted.has(other),
      ),
    );

  return (
    <div id={id} className="[container-type:inline-size] lg:-mt-3">
      <div className="-mx-2 gap-x-6 [@container_(min-width:30rem)]:columns-2">
        {GROUPS.map(([group, sounds]) => (
          <fieldset
            key={group}
            className="min-w-0 break-inside-avoid pb-5"
            disabled={isLocked}
          >
            <legend className="px-2 pb-1 text-sm text-muted-foreground">
              {t(`sounds.groups.${group}`)}
            </legend>
            {sounds.map((sound) => (
              <label
                key={sound}
                className={cn(
                  "flex min-h-10 items-center gap-3 rounded-md px-2 py-1.5 text-sm",
                  isLocked
                    ? "cursor-not-allowed opacity-60"
                    : "cursor-pointer hover:bg-accent/50",
                )}
              >
                {getIconForLabel(
                  sound,
                  "audio",
                  "size-4 shrink-0 text-muted-foreground",
                )}
                <span className="min-w-0 flex-1">
                  {getTranslatedLabel(sound, "audio")}
                  {isOftenMissed(sound) && (
                    <span className="block text-xs text-muted-foreground">
                      {t("sounds.oftenMissed")}
                    </span>
                  )}
                </span>
                <Switch
                  checked={wanted.has(sound)}
                  disabled={isLocked}
                  onCheckedChange={(isWanted) => change(sound, isWanted)}
                />
              </label>
            ))}
          </fieldset>
        ))}
      </div>
    </div>
  );
}
