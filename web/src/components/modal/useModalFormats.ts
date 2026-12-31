import { useTranslation } from "react-i18next";

/** Returns functions that write down dollars, and the day on which there's new credit. */
export function useModalFormats() {
  const { i18n } = useTranslation();

  return {
    formatDollars: (dollars: number) =>
      dollars.toLocaleString(i18n.language, {
        style: "currency",
        currency: "USD",
        currencyDisplay: "narrowSymbol",
      }),
    // a month starts at the same moment for everybody at Modal
    formatDay: (time: number) =>
      new Date(time * 1000).toLocaleDateString(i18n.language, {
        month: "long",
        day: "numeric",
        timeZone: "UTC",
      }),
  };
}
