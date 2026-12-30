/** Browsers and Modal have to read the answers of a model in the same way. */
import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import {
  decode,
  findRoom,
  type Output,
} from "../../src/lib/model-library/decode";
import type { ModelSpec } from "../../src/lib/model-library/spec";

type Case = {
  spec: ModelSpec;
  outputs: Record<string, { dims: number[]; values: number[] }>;
  picture: { width: number; height: number };
  min_score: number;
  room: [width: number, height: number];
  /** The number, the score, and the sides of the box. */
  found: number[][];
};

/** The same ones as in frigate/test/test_model_library.py. */
const CASES: Case[] = JSON.parse(
  readFileSync("../frigate/test/fixtures/library_looks.json", "utf-8"),
);

test.describe("Answers of models from the library @medium @mobile", () => {
  for (const [index, testCase] of CASES.entries()) {
    const { spec, picture, min_score } = testCase;

    test(`${index + 1}: ${spec.family}, ${picture.width}×${picture.height}`, () => {
      const room = findRoom(spec, picture);
      expect([room.width, room.height]).toEqual(testCase.room);
      const outputs = Object.fromEntries(
        Object.entries(testCase.outputs).map(([name, { dims, values }]) => [
          name,
          { dims, values: Float32Array.from(values) } satisfies Output,
        ]),
      );

      const found = decode(spec, outputs, min_score, room);

      expect(found).toHaveLength(testCase.found.length);
      found.forEach(({ number, score, box }, i) => {
        [number, score, ...box].forEach((value, j) =>
          expect(value).toBeCloseTo(testCase.found[i][j], 3),
        );
      });
    });
  }
});
