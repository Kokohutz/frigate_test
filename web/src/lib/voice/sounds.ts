/** Writes words as signs for sounds, which is what the voices read. */
import { toSpoken } from "./spoken";

/** Guesses how a word is spoken that isn't in the list. */
export type Spell = (word: string) => Promise<string>;

/** How many signs the voices say at once without getting worse. */
const LONGEST = 350;

const VOWELS = /^[ˈˌ]?[AIOQWYaeiouæɑɐɒɔəɛɜɪʊʌᵻ]/;
/** Short forms that would be other words without their capitals. */
const SPELLED_OUT = ["AM", "ID", "IT", "PM", "TV", "UPS", "US"];
/** Letters that aren't just another one with something on top. */
const LETTERS: Record<string, string> = {
  ß: "ss",
  æ: "ae",
  œ: "oe",
  ø: "o",
  ł: "l",
  đ: "d",
  ı: "i",
};

/** @returns What of it can be said in English, without any accents */
export function toLatin(text: string): string {
  return text
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .replace(/[ßæœøłđı]/gi, (letter) => LETTERS[letter.toLowerCase()])
    .replace(/[^a-z',.!?\s-]/gi, " ");
}

/** Some words are spoken in another way if a vowel follows. */
function connect(sounds: string, next: string): string {
  switch (sounds) {
    case "ðə":
      return VOWELS.test(next) ? "ði" : sounds;
    case "tu":
      return VOWELS.test(next) ? "tʊ" : /^[,.!?]?$/.test(next) ? sounds : "tə";
    default:
      return sounds;
  }
}

/** @param words Each word and its sounds, one in each line */
export function readWords(words: string): Map<string, string> {
  return new Map(
    words.split("\n").map((line) => {
      const gap = line.indexOf(" ");
      return [line.slice(0, gap), line.slice(gap + 1)];
    }),
  );
}

export class Sounds {
  constructor(
    private readonly words: Map<string, string>,
    private readonly spell: Spell,
  ) {}

  /** @returns Parts that are short enough, none if there's nothing to say */
  async of(text: string): Promise<string[]> {
    const plain = toLatin(toSpoken(text));
    // whoever writes everything in capitals doesn't want every word to be spelled out
    const isLoud = plain === plain.toUpperCase();
    const pieces = plain.match(/[a-z']*[a-z][a-z']*|[,.!?]/gi) ?? [];
    const said: string[] = [];

    for (const piece of pieces) {
      said.push(/^[,.!?]$/.test(piece) ? piece : await this.say(piece, isLoud));
    }

    if (!said.some((sounds) => /[^,.!?]/.test(sounds))) {
      return [];
    }

    const parts = [""];

    said.forEach((sounds, i) => {
      const isMark = /^[,.!?]$/.test(sounds);
      const next = said[i + 1] ?? "";
      const spoken = connect(sounds, next);
      const last = parts.length - 1;
      const isFull =
        parts[last].length + spoken.length >= LONGEST ||
        // better after a sentence than in the middle of the next one
        (parts[last].length > LONGEST / 2 && /[.!?]$/.test(parts[last]));

      if (isFull && !isMark) {
        parts.push(spoken);
      } else {
        parts[last] += (isMark || parts[last] === "" ? "" : " ") + spoken;
      }
    });

    return parts;
  }

  private async say(word: string, isLoud: boolean): Promise<string> {
    const plain = word.toLowerCase().replace(/^'+|'+$/g, "");
    const known = this.words.get(plain);
    const isLetter = /^[B-HJ-Z]$/i.test(word);
    const isShortForm =
      !isLoud &&
      word.length > 1 &&
      /^[A-Z]+$/.test(word) &&
      (SPELLED_OUT.includes(word) || (!known && word.length <= 5));

    if (
      isLetter ||
      isShortForm ||
      (plain.length > 1 && !known && !/[aeiouy]/.test(plain))
    ) {
      return [...plain.toUpperCase().replaceAll("'", "")]
        .map((letter) => this.words.get(letter))
        .join("");
    }

    if (known) {
      return known;
    }

    if (plain.endsWith("'s")) {
      const name = await this.say(word.slice(0, -2), true);
      return (
        name +
        (/[ptkfθ]$/.test(name) ? "s" : /[szʃʒʧʤ]$/.test(name) ? "ᵻz" : "z")
      );
    }

    return this.spell(word.replaceAll("'", ""));
  }
}
