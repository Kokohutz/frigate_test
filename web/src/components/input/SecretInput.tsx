import { type ComponentProps, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuEye, LuEyeOff } from "react-icons/lu";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { REDACTED_CREDENTIAL_SENTINEL } from "@/lib/const";
import { cn } from "@/lib/utils";

type SecretInputProps = Omit<ComponentProps<typeof Input>, "onChange"> & {
  /** What it is, for screen readers. */
  label: string;
  value: string;
  onChange: (value: string) => void;
};

/**
 * Something secret, like a token. The server only tells that there's one, so it can't be
 * shown again, but it stays as long as nobody enters another one.
 */
export default function SecretInput({
  label,
  value,
  onChange,
  placeholder,
  className,
  ...props
}: SecretInputProps) {
  const { t } = useTranslation(["common"]);
  const [isVisible, setIsVisible] = useState(false);
  const isSaved = value === REDACTED_CREDENTIAL_SENTINEL;

  return (
    <div className={cn("relative", className)}>
      <Input
        // it isn't somebody's password, so it's none of the browser's business
        autoComplete="off"
        autoCorrect="off"
        autoCapitalize="off"
        spellCheck={false}
        {...props}
        type={isVisible ? "text" : "password"}
        className="pr-11"
        value={isSaved ? "" : value}
        placeholder={
          isSaved ? t("credentialField.savedPlaceholder") : placeholder
        }
        onChange={(event) => onChange(event.target.value)}
      />
      <Button
        type="button"
        variant="ghost"
        size="sm"
        className="absolute inset-y-0 right-0 h-full px-3 hover:bg-transparent"
        aria-label={
          isVisible
            ? t("label.hide", { item: label })
            : t("label.show", { item: label })
        }
        disabled={isSaved || !value || props.disabled}
        onClick={() => setIsVisible(!isVisible)}
      >
        {isVisible ? (
          <LuEyeOff className="size-4" />
        ) : (
          <LuEye className="size-4" />
        )}
      </Button>
    </div>
  );
}
