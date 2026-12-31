import { ReactElement, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { baseUrl } from "@/api/baseUrl";
import PlatformAwareDialog from "@/components/overlay/dialog/PlatformAwareDialog";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { type Naming, useGiveName } from "@/hooks/use-names";
import { useGuess } from "@/hooks/use-recognition";
import { kindOf } from "@/lib/paths/kinds";
import { cn } from "@/lib/utils";
import GuessQuestion from "./GuessQuestion";
import NameForm from "./NameForm";

/** How many of the chosen ones are shown. */
const MAX_PICTURES = 5;

type NamePickerProps = {
  /** The tracked objects that are all the same one. */
  ids: string[];
  label: string;
  /** The name that they have now. */
  name?: string | null;
  /**
   * What a single one looks like, if that's another picture than the saved one. Null if
   * it isn't.
   */
  picture?: Promise<string | null>;
  /** Whether it opens out of a dialog. */
  isNested?: boolean;
  /** What opens it. */
  children: ReactElement;
  /** Does the saving, for pages that have more to do about it. */
  giveName?: (ids: string[], name: string) => Promise<boolean>;
  onNamed?: (name: string) => void;
  /** @param former - What they are called again */
  onUndone?: (former: Naming[]) => void;
  onOpenChange?: (isOpen: boolean) => void;
};

/** Ask who it is: somebody who's known already, or somebody new. */
export default function NamePicker({
  ids,
  label,
  name,
  picture,
  isNested,
  children,
  giveName,
  onNamed,
  onUndone,
  onOpenChange,
}: NamePickerProps) {
  const [isOpen, setIsOpenHere] = useState(false);
  const setIsOpen = (isOpen: boolean) => {
    setIsOpenHere(isOpen);
    onOpenChange?.(isOpen);
  };

  return (
    <PlatformAwareDialog
      open={isOpen}
      onOpenChange={setIsOpen}
      trigger={children}
      // as high as there's room, which only a popover knows
      contentClassName="scrollbar-container max-h-[min(70dvh,var(--radix-popover-content-available-height,70dvh))] w-full overflow-y-auto p-4 md:w-80"
      isNested={isNested}
      content={
        <Content
          ids={ids}
          label={label}
          name={name}
          picture={picture}
          giveName={giveName}
          onNamed={(name) => {
            setIsOpen(false);
            onNamed?.(name);
          }}
          onUndone={onUndone}
        />
      }
    />
  );
}

function Content({
  ids,
  label,
  name,
  picture,
  giveName,
  onNamed,
  onUndone,
}: Omit<
  NamePickerProps,
  "isNested" | "children" | "onNamed" | "onOpenChange"
> & {
  onNamed: (name: string) => void;
}) {
  const { t } = useTranslation(["components/names"]);
  const giveNameHere = useGiveName();
  const [isSaving, setIsSaving] = useState(false);
  const isPerson = kindOf(label) === "people";
  // with another picture, it may be about somebody else than what is saved
  const isAsking = isPerson && !name && !picture && ids.length === 1;
  const guess = useGuess(isAsking ? ids[0] : null);

  const save = async (name: string) => {
    setIsSaving(true);

    const saving = giveName
      ? giveName(ids, name)
      : giveNameHere(ids, name, { onUndone });

    if (await saving) {
      onNamed(name);
    }

    setIsSaving(false);
  };

  return (
    <div className="flex flex-col gap-3">
      <div>
        <h3 className="text-base font-medium">
          {t(isPerson ? "title.person" : "title.other")}
        </h3>
        <p className="text-sm text-muted-foreground">
          {ids.length > 1
            ? t("description.several", { count: ids.length })
            : name
              ? t("description.now", { name })
              : t("description.one")}
        </p>
      </div>
      <Pictures ids={ids} picture={picture} />
      {guess && (
        <GuessQuestion
          id={ids[0]}
          guess={guess}
          isBusy={isSaving}
          onYes={() => void save(guess.name)}
        />
      )}
      <NameForm
        label={label}
        name={name}
        isBusy={isSaving}
        onSave={(name) => void save(name)}
      />
      {name && (
        <Button
          size="sm"
          variant="ghost"
          className="h-10 self-start px-2 text-danger"
          disabled={isSaving}
          onClick={() => void save("")}
        >
          {t("remove")}
        </Button>
      )}
    </div>
  );
}

/** Whom the name will be about. */
function Pictures({ ids, picture }: Pick<NamePickerProps, "ids" | "picture">) {
  // undefined until it's there
  const [address, setAddress] = useState<string | null>();

  useEffect(() => {
    let isCurrent = true;
    void picture?.then((address) => isCurrent && setAddress(address));
    return () => {
      isCurrent = false;
    };
  }, [picture]);

  if (picture && address !== null) {
    return address ? (
      <img
        className="h-32 max-w-full self-start rounded-md object-contain"
        src={address}
        alt=""
        data-testid="live-cut-out"
      />
    ) : (
      <Skeleton className="h-32 w-16" />
    );
  }

  return (
    <div className="flex gap-1.5">
      {ids.slice(0, MAX_PICTURES).map((id) => (
        <img
          key={id}
          className={cn(
            "rounded-md bg-secondary object-cover",
            ids.length > 1 ? "size-12" : "size-32",
          )}
          src={`${baseUrl}api/events/${id}/thumbnail.webp`}
          alt=""
        />
      ))}
    </div>
  );
}
