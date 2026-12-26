export const getUnitSize = (MB: number) => {
  if (MB === null || isNaN(MB) || MB < 0) return "Invalid number";
  if (MB < 1024) return `${MB.toFixed(2)} MiB`;
  if (MB < 1048576) return `${(MB / 1024).toFixed(2)} GiB`;

  return `${(MB / 1048576).toFixed(2)} TiB`;
};

const UNITS = ["MiB", "GiB", "TiB"];

/** A size with no more than three digits, such as "9.37 GiB" or "812 MiB". */
export const getShortUnitSize = (MB: number, language?: string) => {
  let size = Math.max(0, MB);
  let unit = 0;

  while (size >= 999.5 && unit < UNITS.length - 1) {
    size /= 1024;
    unit++;
  }

  return `${size.toLocaleString(language, { maximumSignificantDigits: 3 })} ${UNITS[unit]}`;
};

export const getUnitSizeFromBytes = (bytes: number) => {
  if (bytes === null || isNaN(bytes) || bytes < 0) return "Invalid number";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1048576) return `${(bytes / 1024).toFixed(2)} KiB`;

  return getUnitSize(bytes / 1048576);
};
