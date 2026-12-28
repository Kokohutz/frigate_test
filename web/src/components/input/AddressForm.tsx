import { type FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { getOwnAddress } from "@/components/messages/address";

type AddressFormProps = {
  id: string;
  label: string;
  desc: string;
  placeholder: string;
  address: string;
  /** Tells itself if it goes wrong. */
  onSave: (address: string) => Promise<unknown>;
};

/** How people reach Frigate, which only they know. Offers the address of this page. */
export default function AddressForm({
  id,
  label,
  desc,
  placeholder,
  address,
  onSave,
}: AddressFormProps) {
  const { t } = useTranslation(["common"]);
  const [entered, setEntered] = useState(address);
  const [isBusy, setIsBusy] = useState(false);
  const own = getOwnAddress();

  const save = (event: FormEvent) => {
    event.preventDefault();
    setIsBusy(true);
    onSave(entered.trim()).finally(() => setIsBusy(false));
  };

  return (
    <form className="flex flex-col gap-2" onSubmit={save}>
      <div className="flex flex-col gap-1">
        <Label htmlFor={id} className="text-sm font-medium">
          {label}
        </Label>
        <p
          id={`${id}-desc`}
          className="text-pretty text-sm text-muted-foreground"
        >
          {desc}
        </p>
      </div>
      <div className="flex max-w-md gap-2">
        <Input
          id={id}
          type="url"
          autoComplete="off"
          aria-describedby={`${id}-desc`}
          placeholder={placeholder}
          value={entered}
          onChange={(event) => setEntered(event.target.value)}
        />
        <Button
          type="submit"
          className="h-10 shrink-0"
          variant="outline"
          size="sm"
          disabled={isBusy || entered.trim() === address}
        >
          {t("button.save")}
        </Button>
      </div>
      {own && entered !== own && (
        <Button
          type="button"
          className="h-auto self-start whitespace-normal p-0 text-left [overflow-wrap:anywhere]"
          variant="link"
          size="sm"
          onClick={() => setEntered(own)}
        >
          {t("useThisAddress", { address: own })}
        </Button>
      )}
    </form>
  );
}
