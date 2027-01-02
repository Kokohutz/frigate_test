/**
 * Writes a sentence the way it's spoken: "at 3:45pm" becomes "at three forty five P M".
 * The voices only know English.
 */

const ONES = (
  "zero one two three four five six seven eight nine ten eleven twelve thirteen " +
  "fourteen fifteen sixteen seventeen eighteen nineteen"
).split(" ");
const TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split(" ");
const LARGE: [number, string][] = [
  [1e12, "trillion"],
  [1e9, "billion"],
  [1e6, "million"],
  [1000, "thousand"],
  [100, "hundred"],
];
const MONTHS =
  "January February March April May June July August September October November December".split(
    " ",
  );
const IRREGULAR: Record<string, string> = {
  one: "first",
  two: "second",
  three: "third",
  five: "fifth",
  eight: "eighth",
  nine: "ninth",
  twelve: "twelfth",
};

/** From here on, somebody rather reads the digits, such as the number of a parcel. */
const LONGEST_NUMBER = 1e15;

export function sayNumber(number: number): string {
  if (number < 20) {
    return ONES[number];
  }

  if (number < 100) {
    const rest = number % 10;
    return TENS[Math.floor(number / 10) - 2] + (rest ? ` ${ONES[rest]}` : "");
  }

  const [size, name] = LARGE.find(([size]) => number >= size)!;
  const rest = number % size;
  return [
    sayNumber(Math.floor(number / size)),
    name,
    ...(rest === 0
      ? []
      : rest < 100
        ? ["and", sayNumber(rest)]
        : [sayNumber(rest)]),
  ].join(" ");
}

export function sayOrdinal(number: number): string {
  return sayNumber(number).replace(
    /\w+$/,
    (last) =>
      IRREGULAR[last] ??
      (last.endsWith("y") ? last.replace(/y$/, "ieth") : `${last}th`),
  );
}

export function sayYear(year: number): string {
  const [first, last] = [Math.floor(year / 100), year % 100];

  if (year % 1000 < 10) {
    return sayNumber(year);
  }

  return [
    sayNumber(first),
    last === 0 ? "hundred" : last < 10 ? `oh ${ONES[last]}` : sayNumber(last),
  ].join(" ");
}

function sayDigits(digits: string): string {
  return [...digits].map((digit) => ONES[Number(digit)]).join(" ");
}

/** @param text Such as 1,234.5 */
function sayAmount(text: string): string {
  const [whole, parts] = text.replaceAll(",", "").split(".");
  const isLong = Number(whole) >= LONGEST_NUMBER || /^0\d/.test(whole);
  const said = isLong ? sayDigits(whole) : sayNumber(Number(whole));
  return parts ? `${said} point ${sayDigits(parts)}` : said;
}

function count(text: string, one: string, many: string): string {
  return `${sayAmount(text)} ${Number(text.replaceAll(",", "")) === 1 ? one : many}`;
}

function sayTime(text: string, hour: string, minute = "00", half = ""): string {
  const [hours, minutes] = [Number(hour), Number(minute)];

  if (hours > 23 || minutes > 59) {
    return text;
  }

  const ending = half && (half.toLowerCase() === "a" ? " AM" : " PM");
  const said = sayNumber(hours === 0 ? 12 : hours);
  return (
    said +
    (minutes === 0
      ? ending || " o'clock"
      : ` ${minutes < 10 ? "oh " : ""}${sayNumber(minutes)}${ending}`)
  );
}

function sayDate(text: string, year: string, month: string, day: string) {
  const name = MONTHS[Number(month) - 1];
  const days = Number(day);
  return name && days >= 1 && days <= 31
    ? `${name} ${sayOrdinal(days)}, ${sayYear(Number(year))}`
    : text;
}

const AMOUNT = String.raw`\d+(?:,\d{3})*(?:\.\d+)?`;

const MONEY: Record<string, [one: string, many: string, cents: string]> = {
  $: ["dollar", "dollars", "cents"],
  "€": ["euro", "euros", "cents"],
  "£": ["pound", "pounds", "pence"],
};

const UNITS: Record<string, [one: string, many: string]> = {
  km: ["kilometer", "kilometers"],
  cm: ["centimeter", "centimeters"],
  mm: ["millimeter", "millimeters"],
  m: ["meter", "meters"],
  ft: ["foot", "feet"],
  kg: ["kilogram", "kilograms"],
  lb: ["pound", "pounds"],
  lbs: ["pound", "pounds"],
  min: ["minute", "minutes"],
  mins: ["minute", "minutes"],
  sec: ["second", "seconds"],
  hr: ["hour", "hours"],
  hrs: ["hour", "hours"],
  h: ["hour", "hours"],
  mph: ["mile per hour", "miles per hour"],
  "°C": ["degree Celsius", "degrees Celsius"],
  "°F": ["degree Fahrenheit", "degrees Fahrenheit"],
  "°": ["degree", "degrees"],
  "%": ["percent", "percent"],
};

const SHORT: Record<string, string> = {
  "mr.": "mister",
  "mrs.": "missus",
  "ms.": "miz",
  "dr.": "doctor",
  "prof.": "professor",
  "apt.": "apartment",
  "approx.": "approximately",
  "etc.": "etcetera",
  "no.": "number",
  "e.g.": "for example,",
  "i.e.": "that is,",
};

/** What happens one after the other, as 2026-10-13 isn't three numbers. */
const STEPS: [RegExp, (...match: string[]) => string][] = [
  [/https?:\/\/\S+|www\.\S+/gi, () => "the link"],
  [/\b(\d{4})-(\d{1,2})-(\d{1,2})\b/g, sayDate],
  [/\b(\d{1,2}):(\d{2})(?:\s*([ap])(?:m\b|\.m\.))?/gi, sayTime],
  [
    /\b(1[0-2]|[1-9])\s*([ap])(?:m\b|\.m\.)/gi,
    (text, hour, half) => sayTime(text, hour, "00", half),
  ],
  // the digits of phone numbers, with a short rest between the groups
  [
    /\+?\b\d{2,5}(?:[-\s]\d{2,8}){2,}\b|\b\d{3}-\d{4}\b/g,
    (text) =>
      text
        .replace("+", "plus ")
        .split(/[-\s]+/)
        .map((part) => (/^\d+$/.test(part) ? sayDigits(part) : part))
        .join(", ")
        .replace("plus,", "plus"),
  ],
  [/(^|\s)[-−](?=\d)/g, (_, before) => `${before}minus `],
  [/(\d)\s?[-–—]\s?(?=\d)/g, (_, digit) => `${digit} to `],
  [
    new RegExp(`([$€£])\\s?(${AMOUNT})`, "g"),
    (_, sign, amount) => {
      const [whole, parts] = amount.split(".");
      const [one, many, cents] = MONEY[sign];
      const said = count(whole, one, many);
      return parts?.length === 2 && Number(parts)
        ? `${said} and ${sayNumber(Number(parts))} ${cents}`
        : parts && Number(parts)
          ? `${sayAmount(amount)} ${many}`
          : said;
    },
  ],
  [
    new RegExp(`\\b(${AMOUNT})\\s?€`, "g"),
    (_, amount) => count(amount, "euro", "euros"),
  ],
  [
    new RegExp(
      `\\b(${AMOUNT})\\s?(${Object.keys(UNITS).join("|")})(?![\\w°])`,
      "g",
    ),
    (_, amount, unit) => count(amount, ...UNITS[unit]),
  ],
  [/\b(\d+)(?:st|nd|rd|th)\b/gi, (_, number) => sayOrdinal(Number(number))],
  [
    /\b(?:mrs?|ms|dr|prof|apt|approx|etc)\.|\bno\.(?=\s*\d)|\b(?:e\.g|i\.e)\./gi,
    (text) => SHORT[text.toLowerCase()],
  ],
  [
    /\b(in|since|until|from|of) (1[1-9]\d\d|20\d\d)\b(?![.,]\d)/gi,
    (_, word, year) => `${word} ${sayYear(Number(year))}`,
  ],
  // such as apartment 4B
  [/(\d)(?=[a-z])/gi, (_, digit) => `${digit} `],
  [/([a-z])(?=\d)/gi, (_, letter) => `${letter} `],
  [new RegExp(AMOUNT, "g"), (amount) => ` ${sayAmount(amount)} `],
  [/&/g, () => " and "],
  [/@/g, () => " at "],
  [/\+/g, () => " plus "],
  [/=/g, () => " equals "],
  [/#/g, () => " number "],
  // a pause like that of a comma
  [/\s[-–—]+\s|[—:;()\n]+/g, () => ", "],
  [/…|\.{2,}/g, () => "."],
];

export function toSpoken(text: string): string {
  const plain = text
    .normalize("NFKC")
    .replace(/[‘’´`]/g, "'")
    .replace(/[“”„«»"]/g, "");
  const said = STEPS.reduce(
    (text, [pattern, say]) =>
      text.replace(pattern, (...match: string[]) => say(...match)),
    plain,
  );
  return said
    .replace(/\s+/g, " ")
    .replace(/\s+(?=[,.!?])/g, "")
    .replace(/,+(?=[,.!?])/g, "")
    .replace(/^[,.\s]+|[,\s]+$/g, "");
}
