import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuPencil } from "react-icons/lu";
import useSWR from "swr";
import NameForm from "@/components/names/NameForm";
import PlatformAwareDialog from "@/components/overlay/dialog/PlatformAwareDialog";
import { Button } from "@/components/ui/button";
import { type KnownName, useChangeName } from "@/hooks/use-names";
import { isSameName } from "@/lib/names";
import { kindOf } from "@/lib/paths/kinds";
import type { FrigateConfig } from "@/types/frigateConfig";

type ChangeNameProps = {
  person: KnownName;
  /** Everybody, as two of them may be the same one. */
  people: KnownName[];
  /** @param name - What they are called now, empty if they have no name any more. */
  onChanged: (name: string) => void;
};

/** Correct somebody's name, tell that two are the same, or take the name away. */
export default function ChangeName({
  person,
  people,
  onChanged,
}: ChangeNameProps) {
  const { t } = useTranslation(["components/names"]);
  const [isOpen, setIsOpen] = useState(false);

  return (
    <PlatformAwareDialog
      open={isOpen}
      onOpenChange={setIsOpen}
      trigger={
        <Button
          size="icon"
          variant="ghost"
          className="size-9 shrink-0 text-muted-foreground"
          aria-label={t("change")}
          title={t("change")}
        >
          <LuPencil className="size-4" />
        </Button>
      }
      contentClassName="scrollbar-container max-h-[70dvh] w-full overflow-y-auto p-4 md:w-80"
      content={
        <Steps
          person={person}
          people={people}
          onChanged={(name) => {
            setIsOpen(false);
            onChanged(name);
          }}
        />
      }
    />
  );
}

/** It can't be undone, so there's a question first. */
type Question = { kind: "merge"; other: string } | { kind: "forget" };

function Steps({ person, people, onChanged }: ChangeNameProps) {
  const { t } = useTranslation(["components/names", "common"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const { rename, forget } = useChangeName();
  const [question, setQuestion] = useState<Question | null>(null);
  const [isBusy, setIsBusy] = useState(false);
  const { name, label, count } = person;
  const waiting =
    config?.messages?.rules.filter(({ names }) =>
      names.some((other) => isSameName(other, name)),
    ).length ?? 0;

  const change = async (newName: string) => {
    setIsBusy(true);
    const isDone = newName
      ? await rename(person, newName)
      : await forget(person);
    setIsBusy(false);

    if (isDone) {
      onChanged(newName);
    }
  };

  if (question?.kind === "merge") {
    const { other } = question;
    return (
      <Confirm
        title={t("person.merge.title", { name, other })}
        action={t("person.merge.button")}
        isBusy={isBusy}
        onConfirm={() => void change(other)}
        onCancel={() => setQuestion(null)}
      >
        <p>{t("person.merge.description", { name, other, count })}</p>
      </Confirm>
    );
  }

  if (question?.kind === "forget") {
    return (
      <Confirm
        title={t("person.forget.title", { name })}
        action={t("person.forget.button")}
        isDestructive
        isBusy={isBusy}
        onConfirm={() => void change("")}
        onCancel={() => setQuestion(null)}
      >
        <p>{t("person.forget.description", { count })}</p>
        {waiting > 0 && (
          <p>{t("person.forget.rules", { name, count: waiting })}</p>
        )}
      </Confirm>
    );
  }

  return (
    <div className="flex flex-col gap-3">
      <div>
        <h3 className="text-base font-medium">{t("change")}</h3>
        <p className="text-sm text-muted-foreground">
          {t("person.called", { name, count })}
        </p>
      </div>
      <NameForm
        label={label}
        name={name}
        isCorrecting
        isBusy={isBusy}
        onSave={(newName) => {
          const isTaken = people.some(
            (other) =>
              other.name === newName && kindOf(other.label) === kindOf(label),
          );

          if (isTaken) {
            setQuestion({ kind: "merge", other: newName });
          } else {
            void change(newName);
          }
        }}
      />
      <Button
        size="sm"
        variant="ghost"
        className="-mx-2 h-10 self-start px-2 text-danger"
        disabled={isBusy}
        onClick={() => setQuestion({ kind: "forget" })}
      >
        {t("person.forget.button")}
      </Button>
    </div>
  );
}

type ConfirmProps = {
  title: string;
  children: ReactNode;
  action: string;
  isDestructive?: boolean;
  isBusy: boolean;
  onConfirm: () => void;
  onCancel: () => void;
};

function Confirm({
  title,
  children,
  action,
  isDestructive = false,
  isBusy,
  onConfirm,
  onCancel,
}: ConfirmProps) {
  const { t } = useTranslation(["common"]);

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-col gap-2 text-sm text-muted-foreground">
        <h3 className="text-base font-medium text-primary">{title}</h3>
        {children}
      </div>
      <div className="flex flex-wrap justify-end gap-2">
        {/* the one that changes nothing is the first for the keyboard */}
        <Button size="sm" autoFocus disabled={isBusy} onClick={onCancel}>
          {t("button.cancel")}
        </Button>
        <Button
          size="sm"
          variant={isDestructive ? "destructive" : "select"}
          disabled={isBusy}
          onClick={onConfirm}
        >
          {action}
        </Button>
      </div>
    </div>
  );
}
