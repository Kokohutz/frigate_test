/** The cameras of a made-up home, for the pictures in the README. */
import {
  type Animal,
  type Box,
  type Car,
  dice,
  drawAnimal,
  drawCar,
  Drawing,
  drawPerson,
  HEIGHT,
  type Light,
  mix,
  type Person,
  type Point,
  type View,
  WIDTH,
} from "./draw";

export type CameraName = "front_door" | "garage" | "backyard";
export type Time = "day" | "evening" | "night";

const LIGHTS: Record<Time, Light> = {
  day: {
    sun: [0.75, 0.45, -1],
    sky: "#7db8e6",
    haze: "#dcebf3",
    fading: [12, 75],
  },
  evening: {
    sun: [-0.95, 0.5, -0.6],
    sky: "#55659f",
    haze: "#f1bd9c",
    fading: [10, 65],
    tint: ["#ff7a2f", 0.13],
  },
  night: {
    sky: "#05070a",
    haze: "#07090c",
    fading: [5, 26],
    isInfrared: true,
  },
};

/** A picture of one of the cameras, into which people can walk. */
export class Shot {
  constructor(private readonly drawing: Drawing) {}

  person(person: Person): Box {
    return drawPerson(this.drawing, person);
  }

  animal(animal: Animal): Box {
    return drawAnimal(this.drawing, animal);
  }

  car(car: Car): Box {
    return drawCar(this.drawing, car);
  }

  /** Where somebody's feet are in the picture, as shares of it. */
  footOf([x, y]: [number, number]): [number, number] {
    const place = this.drawing.project([x, y, 0]);
    return [place.x / WIDTH, place.y / HEIGHT];
  }

  /** The place where somebody's feet are, the other way round. */
  placeOf([x, y]: [number, number]): [number, number] {
    return this.drawing.placeOf(x * WIDTH, y * HEIGHT);
  }

  toString(part?: Box, width?: number): string {
    return this.drawing.toString(part, width);
  }

  /** The way frigate/messages/picture.py shows somebody: framed, and enlarged. */
  toMessage(box: Box): string {
    const part = around(box, 0.3, (box[2] - box[0]) / (box[3] - box[1]) + 0.3);
    const [left, top, right, bottom] = [box, part].map((sides) =>
      sides.map((side, i) => side * (i % 2 ? HEIGHT : WIDTH)),
    )[0];
    const seen = part.map((side, i) => side * (i % 2 ? HEIGHT : WIDTH));
    const [width, height] = [seen[2] - seen[0], seen[3] - seen[1]];
    const scale = (0.52 * HEIGHT) / height;
    const x = left + right > WIDTH ? 16 : WIDTH - 16 - width * scale;
    const y = HEIGHT - 16 - height * scale;
    const frame = (color: string, size: number) =>
      `<rect x="${left - 4}" y="${top - 4}" width="${right - left + 8}" height="${bottom - top + 8}" fill="none" stroke="${color}" stroke-width="${size}"/>`;
    const corner = `x="${x}" y="${y}" width="${width * scale}" height="${height * scale}"`;

    return this.drawing.toString(
      undefined,
      undefined,
      `${frame("#14181e", 9)}${frame("#5c7cfa", 5)}
<svg ${corner} viewBox="${seen[0]} ${seen[1]} ${width} ${height}"><use href="#all"/></svg>
<rect ${corner} fill="none" stroke="#14181e" stroke-width="7"/><rect ${corner} fill="none" stroke="#fff" stroke-width="4"/>`,
    );
  }
}

/** The part of a picture around a box, with some room and the wanted shape. */
export function around(box: Box, room = 0.35, ratio = 1): Box {
  const [width, height] = [
    (box[2] - box[0]) * WIDTH * (1 + 2 * room),
    (box[3] - box[1]) * HEIGHT * (1 + 2 * room),
  ];
  const size = [
    Math.min(1, Math.max(width, height * ratio) / WIDTH),
    Math.min(1, Math.max(height, width / ratio) / HEIGHT),
  ];
  const start = [0, 1].map((i) =>
    Math.min(1 - size[i], Math.max(0, (box[i] + box[i + 2]) / 2 - size[i] / 2)),
  );
  return [start[0], start[1], start[0] + size[0], start[1] + size[1]];
}

export function shoot(camera: CameraName, time: Time = "day"): Shot {
  const { view, build } = CAMERAS[camera];
  const drawing = new Drawing(view, LIGHTS[time]);
  build(drawing, time);
  return new Shot(drawing);
}

/* ---------- the places ---------- */

const GRASS = "#7ea864";

/** A lawn, with the stripes that the mower left. */
function lawn(
  drawing: Drawing,
  [x1, y1]: [number, number],
  [x2, y2]: [number, number],
  step = 1.6,
) {
  drawing.rectangle(GRASS, [x1, y1], [x2, y2]);

  for (let y = y1, i = 0; y < y2; y += step, i++) {
    if (i % 2) {
      drawing.rectangle(
        mix(GRASS, "#a6cb84", 0.35),
        [x1, y],
        [x2, Math.min(y2, y + step)],
      );
    }
  }
}

/** Slabs with gaps between them. */
function slabs(
  drawing: Drawing,
  color: string,
  [x1, y1]: [number, number],
  [x2, y2]: [number, number],
  size: number,
  seed: number,
) {
  const next = dice(seed);
  drawing.rectangle(mix(color, "#2b3038", 0.25), [x1, y1], [x2, y2]);

  for (let y = y1; y < y2 - 0.01; y += size) {
    for (let x = x1; x < x2 - 0.01; x += size) {
      drawing.rectangle(
        mix(color, next() < 0.5 ? "#ffffff" : "#8b8f96", next() * 0.14),
        [x + 0.02, y + 0.02],
        [Math.min(x2, x + size) - 0.02, Math.min(y2, y + size) - 0.02],
      );
    }
  }
}

/** Something flat on a wall that looks towards the camera. */
function panel(
  drawing: Drawing,
  color: string,
  [x1, z1]: [number, number],
  [x2, z2]: [number, number],
  y: number,
  closer = 0.3,
) {
  drawing.face(
    color,
    [
      [x1, y, z1],
      [x2, y, z1],
      [x2, y, z2],
      [x1, y, z2],
    ],
    { closer },
  );
}

function windowAt(
  drawing: Drawing,
  [x, z]: [number, number],
  y: number,
  [width, height]: [number, number],
  isLit: boolean,
  closer = 0.3,
) {
  const glass = isLit ? "#ffd98c" : "#4a6378";
  panel(
    drawing,
    "#f3f1ec",
    [x - width / 2 - 0.1, z - 0.1],
    [x + width / 2 + 0.1, z + height + 0.1],
    y,
    closer,
  );
  panel(
    drawing,
    glass,
    [x - width / 2, z],
    [x - 0.04, z + height],
    y,
    closer + 0.1,
  );
  panel(
    drawing,
    glass,
    [x + 0.04, z],
    [x + width / 2, z + height],
    y,
    closer + 0.1,
  );
}

/** A house on the other side of the street. */
function house(
  drawing: Drawing,
  [x1, x2]: [number, number],
  [y1, y2]: [number, number],
  wall: string,
  roof: string,
  isLit: boolean,
) {
  const [height, top] = [5.4, 8];
  const middle = (x1 + x2) / 2;
  drawing.block(wall, [x1, y1, 0], [x2, y2, height]);
  // the roof, with its slope towards the street
  const eave = 0.5;
  drawing.face(
    drawing.shade(roof, [0, -0.6, 0.8]),
    [
      [x1 - eave, y1 - eave, height - 0.15],
      [x2 + eave, y1 - eave, height - 0.15],
      [x2 - 1.2, (y1 + y2) / 2, top],
      [x1 + 1.2, (y1 + y2) / 2, top],
    ],
    { closer: 0.6 },
  );

  for (const x of [middle - (x2 - x1) * 0.3, middle + (x2 - x1) * 0.3]) {
    windowAt(drawing, [x, 3.4], y1, [1.5, 1.2], isLit && x < middle, 0.8);
    windowAt(drawing, [x, 0.9], y1, [1.7, 1.3], isLit && x > middle, 0.8);
  }

  panel(drawing, "#5b4636", [middle - 0.55, 0], [middle + 0.55, 2.15], y1, 0.8);
}

/** A fence of upright boards, along x or along y. */
function fence(
  drawing: Drawing,
  color: string,
  [x1, y1]: [number, number],
  [x2, y2]: [number, number],
  { height = 1.8, board = 0.45, seed = 1, gap = 0.04 } = {},
) {
  const next = dice(seed);
  const length = Math.hypot(x2 - x1, y2 - y1);
  const count = Math.round(length / board);
  const isAcross = y1 === y2;

  for (let i = 0; i < count; i++) {
    const [from, to] = [i / count, (i + 1 - gap / board) / count];
    const [ax, ay] = [x1 + (x2 - x1) * from, y1 + (y2 - y1) * from];
    const [bx, by] = [x1 + (x2 - x1) * to, y1 + (y2 - y1) * to];
    const tone = mix(color, next() < 0.5 ? "#ffffff" : "#1c140d", next() * 0.1);
    drawing.face(
      drawing.shade(tone, isAcross ? [0, -1, 0] : [x1 < 0 ? 1 : -1, 0, 0]),
      [
        [ax, ay, 0.05],
        [bx, by, 0.05],
        [bx, by, height],
        [ax, ay, height],
      ],
    );
  }

  drawing.shadow([
    [x1, y1, 0],
    [x2, y2, 0],
    [x1, y1, height],
    [x2, y2, height],
  ]);
}

/** A white picket fence. */
function pickets(drawing: Drawing, x1: number, x2: number, y: number) {
  const white = drawing.shade("#f7f5f0", [0, -1, 0]);

  for (const z of [0.35, 0.72]) {
    panel(drawing, mix(white, "#7d8791", 0.12), [x1, z], [x2, z + 0.09], y, 0);
  }

  for (let x = x1; x <= x2 + 0.01; x += 0.24) {
    drawing.face(
      white,
      [
        [x - 0.045, y, 0.04],
        [x + 0.045, y, 0.04],
        [x + 0.045, y, 0.92],
        [x, y, 1],
        [x - 0.045, y, 0.92],
      ],
      { closer: 0.02 },
    );
  }

  drawing.shadow([
    [x1, y, 0],
    [x2, y, 0],
    [x1, y, 0.55],
    [x2, y, 0.55],
  ]);
}

function flowers(
  drawing: Drawing,
  [x1, y1]: [number, number],
  [x2, y2]: [number, number],
  colors: string[],
  seed: number,
) {
  const next = dice(seed);
  drawing.rectangle("#6d5540", [x1, y1], [x2, y2]);
  const count = Math.round((x2 - x1) * (y2 - y1) * 26);

  for (let i = 0; i < count; i++) {
    const point: Point = [
      x1 + (x2 - x1) * next(),
      y1 + (y2 - y1) * next(),
      0.1 + next() * 0.22,
    ];
    const { x, y, scale } = drawing.project(point);
    const isFlower = next() < 0.45;
    const color = isFlower
      ? colors[Math.floor(next() * colors.length)]
      : mix("#4f7d43", "#86b06a", next());
    const size = (isFlower ? 0.055 : 0.1) * scale;
    drawing.add(
      drawing.distance(point),
      `<circle cx="${x}" cy="${y}" r="${size.toFixed(1)}" fill="${color}"/>`,
    );
  }
}

/** A glowing lamp. */
function lamp(drawing: Drawing, point: Point, isOn: boolean, size = 1.6) {
  const { x, y, scale } = drawing.project(point);
  const depth = drawing.distance(point) - 0.9;

  if (isOn) {
    const id = `lamp-${Math.round(x)}`;
    drawing.add(
      depth,
      `<radialGradient id="${id}"><stop stop-color="#ffe2a0" stop-opacity=".85"/><stop offset="1" stop-color="#ffc766" stop-opacity="0"/></radialGradient><circle cx="${x}" cy="${y}" r="${(size * scale).toFixed(1)}" fill="url(#${id})"/>`,
    );
  }

  drawing.add(
    depth - 0.1,
    `<circle cx="${x}" cy="${y}" r="${(0.1 * scale).toFixed(1)}" fill="${isOn ? "#fff3cf" : "#e9e6df"}"/>`,
  );
}

function bin(drawing: Drawing, [x, y]: [number, number], color: string) {
  drawing.block(color, [x - 0.3, y - 0.35, 0.05], [x + 0.3, y + 0.35, 1]);
  drawing.block(
    mix(color, "#0c1118", 0.25),
    [x - 0.33, y - 0.4, 1],
    [x + 0.33, y + 0.38, 1.08],
    { hasShadow: false },
  );
}

function frontDoor(drawing: Drawing, time: Time) {
  const isDark = time !== "day";
  const kerb = "#d5d7da";
  // the other side of the street
  drawing.rectangle(mix(GRASS, "#5f8a4e", 0.4), [-90, 23], [90, 90]);
  drawing.rectangle("#c3c7cc", [-90, 21.2], [90, 23]);
  drawing.rectangle("#6d747e", [-90, 14.4], [90, 21.2]);

  for (let x = -40; x < 40; x += 4) {
    drawing.rectangle("#e8e6da", [x, 17.72], [x + 2, 17.86]);
  }

  drawing.rectangle(kerb, [-90, 14.2], [90, 14.4]);
  drawing.rectangle("#c8ccd1", [-90, 12], [90, 14.2]);

  for (let x = -20; x < 20; x += 2) {
    drawing.rectangle("#aeb4bb", [x, 12], [x + 0.05, 14.2]);
  }

  // the garden
  lawn(drawing, [-22, 0], [22, 12]);
  slabs(drawing, "#cdc3b3", [-0.4, 1.8], [1.6, 12], 1, 7);
  slabs(drawing, "#b8a28a", [-2.6, 0], [3.8, 1.8], 0.8, 3);
  drawing.rectangle("#5a4a41", [-0.1, 0.9], [1.3, 1.6]);
  flowers(
    drawing,
    [-1.25, 2.4],
    [-0.5, 10.6],
    ["#f2c14e", "#e4572e", "#ffffff"],
    11,
  );
  flowers(
    drawing,
    [1.7, 2.4],
    [2.45, 10.6],
    ["#d65db1", "#ffffff", "#845ec2"],
    12,
  );
  pickets(drawing, -15, -0.55, 11.7);
  pickets(drawing, 1.75, 15, 11.7);

  for (const x of [-0.5, 1.7]) {
    drawing.block("#f2efe8", [x - 0.09, 11.6, 0], [x + 0.09, 11.8, 1.25]);
  }

  drawing.block("#3d4754", [2.55, 11.3, 0], [2.65, 11.4, 1]);
  drawing.block("#bf4b3f", [2.4, 11.2, 1], [2.8, 11.5, 1.35]);

  drawing.tree("#5e8f4a", [-6.4, 8.2], 5.4, 21);
  drawing.leaves("#6d9a52", [6.2, 9.6, 0.75], 1, 31);
  drawing.leaves("#5f8c50", [7.9, 9.9, 0.9], 1.15, 32);
  drawing.leaves("#78a45b", [-3.6, 10.4, 0.55], 0.75, 33);

  // the neighbours
  house(drawing, [-24, -13], [28, 36], "#e6d9c3", "#8c5a48", isDark);
  house(drawing, [-9, 2.4], [28, 36], "#d3dce3", "#56606d", isDark);
  house(drawing, [6.8, 18], [28, 36], "#ecd2b4", "#7c4f42", isDark);
  house(drawing, [22, 33], [28, 36], "#dfe3d6", "#5d6a58", isDark);
  drawing.tree("#68935a", [4.5, 25], 6.2, 41);
  drawing.tree("#5a8550", [-11, 25.5], 6.8, 44);
  drawing.tree("#6b9a5c", [20, 25], 6.4, 47);
  drawCar(drawing, { at: [-9.5, 20.1], along: "x", color: "#4b6f94" });
}

function garage(drawing: Drawing, time: Time) {
  const isDark = time !== "day";
  const wall = "#e4dccd";
  drawing.rectangle(mix(GRASS, "#4f7a45", 0.35), [-60, 13], [60, 90]);
  lawn(drawing, [-24, 0], [24, 14], 1.4);
  slabs(drawing, "#c2c4c4", [-3.4, 0], [4.6, 11.6], 2, 5);
  slabs(drawing, "#b8a894", [4.6, 2], [6.4, 11.6], 0.6, 8);

  // the garage
  const y = 11.6;
  drawing.block(wall, [-4, y, 0], [5, y + 6, 3], { top: "#6a5a50" });
  drawing.face(
    drawing.shade("#86594a", [0, -0.7, 0.7]),
    [
      [-4.5, y - 0.6, 2.9],
      [5.5, y - 0.6, 2.9],
      [4.6, y + 2.6, 4.9],
      [-3.6, y + 2.6, 4.9],
    ],
    { closer: 1 },
  );

  for (let z = 0; z < 2.3; z += 0.575) {
    panel(
      drawing,
      mix("#f4f2ec", "#aab1b8", z === 0 ? 0.18 : 0.08),
      [-2.7, z],
      [2.7, z + 0.545],
      y,
      0.8,
    );
  }

  for (const x of [-2, -0.67, 0.67, 2]) {
    panel(
      drawing,
      isDark ? "#ffd58a" : "#5a7488",
      [x - 0.42, 1.83],
      [x + 0.42, 2.17],
      y,
      1,
    );
  }

  // the side door
  panel(drawing, "#f4f2ec", [3.25, 0], [4.45, 2.25], y, 0.8);
  panel(drawing, "#46637c", [3.35, 0], [4.35, 2.15], y, 0.9);
  lamp(drawing, [3.05, y - 0.15, 2.35], isDark);
  lamp(drawing, [-3.1, y - 0.15, 2.35], isDark);

  bin(drawing, [5.4, 9.9], "#3f5f4c");
  bin(drawing, [6.2, 9.9], "#3c4f6d");

  for (let hedge = 0; hedge < 9; hedge++) {
    drawing.leaves(
      mix("#5b8a4d", "#789f58", (hedge % 3) / 2),
      [-7.6 - (hedge % 2) * 0.3, 3 + hedge * 1.35, 0.95],
      1.15,
      50 + hedge,
    );
  }

  drawing.tree("#628f50", [-9.5, 16], 7, 71);
  drawing.tree("#557f49", [9.8, 15], 6.4, 74);
  drawing.tree("#6b975a", [14.5, 19], 7.5, 77);
  house(drawing, [10, 22], [27, 35], "#d9d2c4", "#6d5148", isDark);
  house(drawing, [-24, -12], [27, 35], "#cfd8de", "#59616c", isDark);
}

function backyard(drawing: Drawing, time: Time) {
  const isDark = time !== "day";
  const wood = "#b98a5e";
  drawing.rectangle(mix(GRASS, "#4f7a45", 0.35), [-90, 19], [90, 90]);
  lawn(drawing, [-11, 5.2], [11, 19]);
  slabs(drawing, "#c98f6e", [-11, 0], [11, 5.2], 0.95, 4);
  // stepping stones to the shed
  [
    [2.7, 6.1],
    [3.6, 7.5],
    [4.5, 8.9],
    [5.3, 10.3],
    [6, 11.6],
    [6.4, 12.8],
  ].forEach(([x, y]) => {
    const points = Array.from({ length: 10 }, (_, i): [number, number] => [
      x + Math.cos((i / 10) * 2 * Math.PI) * 0.48,
      y + Math.sin((i / 10) * 2 * Math.PI) * 0.4,
    ]);
    drawing.floor("#cfcabf", points);
  });

  fence(drawing, wood, [-11, 19], [11, 19], { seed: 5 });
  fence(drawing, wood, [-11, 1], [-11, 19], { seed: 6 });
  fence(drawing, wood, [11, 1], [11, 19], { seed: 7 });
  flowers(
    drawing,
    [-10.6, 17.6],
    [2, 18.7],
    ["#f2c14e", "#ffffff", "#e4572e", "#d65db1"],
    14,
  );

  // the shed
  const y = 13.6;
  drawing.block("#7d98a6", [5.2, y, 0], [9.2, y + 3.4, 2.4], {
    top: "#4e5a63",
  });
  drawing.face(
    drawing.shade("#525e69", [0, -0.6, 0.8]),
    [
      [4.9, y - 0.4, 2.35],
      [9.5, y - 0.4, 2.35],
      [9.5, y + 1.9, 3.4],
      [4.9, y + 1.9, 3.4],
    ],
    { closer: 1 },
  );
  panel(drawing, "#f0eee7", [5.75, 0], [7.05, 2.05], y, 0.8);
  panel(drawing, "#5e7a88", [5.85, 0], [6.95, 1.97], y, 0.9);
  windowAt(drawing, [8.2, 1.1], y, [0.9, 0.7], isDark, 0.8);

  // the table with its chairs
  const table: Point = [-3.3, 3.5, 0];
  const plank = "#a87449";

  for (const [dx, dy] of [
    [-0.8, -0.45],
    [0.8, -0.45],
    [-0.8, 0.45],
    [0.8, 0.45],
  ]) {
    drawing.block(
      "#5d4330",
      [table[0] + dx - 0.05, table[1] + dy - 0.05, 0],
      [table[0] + dx + 0.05, table[1] + dy + 0.05, 0.72],
      { hasShadow: false },
    );
  }

  drawing.block(
    plank,
    [table[0] - 1, table[1] - 0.6, 0.72],
    [table[0] + 1, table[1] + 0.6, 0.79],
  );

  for (const x of [-0.55, 0.55]) {
    const [cx, cy] = [table[0] + x, table[1] + 1.05];
    drawing.block(
      "#3f566b",
      [cx - 0.24, cy - 0.24, 0.4],
      [cx + 0.24, cy + 0.24, 0.46],
    );
    drawing.block(
      "#3f566b",
      [cx - 0.24, cy + 0.2, 0.46],
      [cx + 0.24, cy + 0.25, 0.95],
      { hasShadow: false },
    );
  }

  // the grill
  drawing.block("#2c323b", [4.2, 4, 0], [5.2, 4.6, 0.85]);
  drawing.block("#3b434e", [4.15, 3.95, 0.85], [5.25, 4.65, 1.15], {
    hasShadow: false,
  });

  drawing.tree("#5f9049", [-6.8, 13.2], 6.2, 81);
  drawing.leaves("#6b9a53", [-9.6, 7, 0.8], 1, 84);
  drawing.leaves("#5c8a4c", [-9.8, 9, 0.7], 0.9, 85);
  drawing.leaves("#74a05c", [10, 8.5, 0.75], 0.95, 86);
  drawing.tree("#5c884e", [-14, 24], 7.5, 91);
  drawing.tree("#6a9558", [3, 26], 8, 94);
  drawing.tree("#588449", [15, 24], 7.4, 97);
  house(drawing, [-9.5, 0], [31, 39], "#dcd3c5", "#7a5145", isDark);
  house(drawing, [6, 16.5], [32, 40], "#cdd6dc", "#5a6470", isDark);
  lamp(drawing, [4.9, y - 0.1, 2.1], isDark, 1.3);
}

const CAMERAS: Record<
  CameraName,
  { view: View; build: (drawing: Drawing, time: Time) => void }
> = {
  front_door: {
    view: { at: [0.6, -0.4, 3], down: 17, width: 82 },
    build: frontDoor,
  },
  garage: {
    view: { at: [1.2, -0.6, 3.4], down: 16, width: 84 },
    build: garage,
  },
  backyard: {
    view: { at: [0, -0.6, 3.6], down: 17, width: 86 },
    build: backyard,
  },
};
