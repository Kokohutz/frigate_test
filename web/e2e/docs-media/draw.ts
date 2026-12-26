/**
 * Draws a made-up place the way a camera on a wall sees it, as an SVG picture.
 *
 * All sizes are in metres: x goes to the right, y away from the camera, z up.
 */

export const WIDTH = 1280;
export const HEIGHT = 720;

export type Point = [x: number, y: number, z: number];
type Place = [x: number, y: number];
/** Left, top, right and bottom, as shares of the picture. */
export type Box = [number, number, number, number];

export type View = {
  /** Where the camera hangs, and how high. */
  at: Point;
  /** How far it looks down and to the right, in degrees. */
  down: number;
  right?: number;
  /** How wide it sees, in degrees. */
  width: number;
};

export type Light = {
  /** Where the sun's rays go, for shadows. None at night. */
  sun?: Point;
  sky: string;
  /** What everything fades into, also the sky, and from which distance until where. */
  haze: string;
  fading: [from: number, to: number];
  /** Laid over the whole picture, with this opacity. */
  tint?: [color: string, opacity: number];
  /** The camera's own light, which sees no colors. */
  isInfrared?: boolean;
};

const NEAR = 0.4;

/* ---------- colors ---------- */

function channels(color: string): number[] {
  return [1, 3, 5].map((i) => parseInt(color.slice(i, i + 2), 16));
}

/** A color between two others, 0 is the first one. */
export function mix(from: string, to: string, share: number): string {
  const [a, b] = [channels(from), channels(to)];
  const part = Math.min(1, Math.max(0, share));
  return `#${a
    .map((value, i) => Math.round(value + (b[i] - value) * part))
    .map((value) => value.toString(16).padStart(2, "0"))
    .join("")}`;
}

/** Always the same numbers between 0 and 1, so that a picture never changes. */
export function dice(seed: number): () => number {
  let state = seed;
  return () => {
    state = (state * 1664525 + 1013904223) % 4294967296;
    return state / 4294967296;
  };
}

const round = (value: number) => Math.round(value * 10) / 10;

/* ---------- the picture ---------- */

type Shape = { depth: number; svg: string };

export class Drawing {
  private readonly ground: string[] = [];
  private readonly shadows: string[] = [];
  private readonly shapes: Shape[] = [];
  private readonly focus: number;
  private readonly turn: { cd: number; sd: number; cr: number; sr: number };

  constructor(
    private readonly view: View,
    readonly light: Light,
  ) {
    const radians = (degrees: number) => (degrees * Math.PI) / 180;
    this.focus = WIDTH / 2 / Math.tan(radians(view.width) / 2);
    this.turn = {
      cd: Math.cos(radians(view.down)),
      sd: Math.sin(radians(view.down)),
      cr: Math.cos(radians(view.right ?? 0)),
      sr: Math.sin(radians(view.right ?? 0)),
    };
  }

  /** Seen from the camera: to the right, up, and away from it. */
  private look([x, y, z]: Point): Point {
    const { cd, sd, cr, sr } = this.turn;
    const [dx, dy, dz] = [
      x - this.view.at[0],
      y - this.view.at[1],
      z - this.view.at[2],
    ];
    const [side, ahead] = [dx * cr - dy * sr, dx * sr + dy * cr];
    return [side, ahead * sd + dz * cd, ahead * cd - dz * sd];
  }

  private toScreen([side, up, depth]: Point): Place {
    return [
      round(WIDTH / 2 + (side / depth) * this.focus),
      round(HEIGHT / 2 - (up / depth) * this.focus),
    ];
  }

  /** Where a point is in the picture, and how many pixels a metre has there. */
  project(point: Point): { x: number; y: number; scale: number } {
    const seen = this.look(point);
    const [x, y] = this.toScreen(seen);
    return { x, y, scale: this.focus / Math.max(seen[2], NEAR) };
  }

  /** The place on the ground that's at a point of the picture. */
  placeOf(x: number, y: number): Place {
    const { cd, sd, cr, sr } = this.turn;
    const [side, up] = [x - WIDTH / 2, HEIGHT / 2 - y].map(
      (pixels) => pixels / this.focus,
    );
    const height = this.view.at[2];
    const ahead = (height * (cd + up * sd)) / (sd - up * cd);
    const right = side * (ahead * cd + height * sd);
    return [
      this.view.at[0] + right * cr + ahead * sr,
      this.view.at[1] - right * sr + ahead * cr,
    ];
  }

  distance(point: Point): number {
    return this.look(point)[2];
  }

  /** The outline of a flat shape in the picture, without what's behind the camera. */
  outline(points: Point[]): string | null {
    const seen = points.map((point) => this.look(point));
    const kept: Point[] = [];

    seen.forEach((here, i) => {
      const last = seen[(i + seen.length - 1) % seen.length];

      if (here[2] >= NEAR !== last[2] >= NEAR) {
        const share = (NEAR - last[2]) / (here[2] - last[2]);
        kept.push(
          last.map((value, k) => value + (here[k] - value) * share) as Point,
        );
      }

      if (here[2] >= NEAR) {
        kept.push(here);
      }
    });

    return kept.length < 3
      ? null
      : `M${kept.map((point) => this.toScreen(point).join(" ")).join("L")}Z`;
  }

  /** What a color looks like from so far away. */
  private faded(color: string, depth: number): string {
    const [from, to] = this.light.fading;
    return mix(color, this.light.haze, (depth - from) / (to - from));
  }

  /** Whether the camera is on that side of a face. */
  isFacing([x, y, z]: Point, [nx, ny, nz]: Point): boolean {
    const [cx, cy, cz] = this.view.at;
    return (cx - x) * nx + (cy - y) * ny + (cz - z) * nz > 0;
  }

  /** Something flat on the ground. Later ones cover earlier ones. */
  floor(color: string, places: Place[], z = 0, more = "") {
    const points = places.map(([x, y]): Point => [x, y, z]);
    const outline = this.outline(points);

    if (outline) {
      this.ground.push(`<path d="${outline}" fill="${color}" ${more}/>`);
    }
  }

  rectangle(color: string, [x1, y1]: Place, [x2, y2]: Place, z = 0) {
    this.floor(
      color,
      [
        [x1, y1],
        [x2, y1],
        [x2, y2],
        [x1, y2],
      ],
      z,
    );
  }

  /** Any flat shape, which hides what's behind it. */
  face(color: string, points: Point[], { closer = 0, more = "" } = {}) {
    const outline = this.outline(points);

    if (outline) {
      const depth =
        points.reduce((sum, point) => sum + this.distance(point), 0) /
        points.length;
      const fill = color.startsWith("#") ? this.faded(color, depth) : color;
      this.shapes.push({
        depth: depth - closer,
        svg: `<path d="${outline}" fill="${fill}" stroke="${fill}" stroke-width=".6" stroke-linejoin="round" ${more}/>`,
      });
    }
  }

  /** Anything drawn by hand, at a certain distance. */
  add(depth: number, svg: string) {
    this.shapes.push({ depth, svg });
  }

  /** The shadow of something on the ground. */
  shadow(points: Point[]) {
    const { sun } = this.light;

    if (!sun) {
      return;
    }

    const hull = around(
      points.map(([x, y, z]): Place => [
        x - (sun[0] / sun[2]) * z,
        y - (sun[1] / sun[2]) * z,
      ]),
    );
    const outline = this.outline(hull.map(([x, y]): Point => [x, y, 0]));

    if (outline) {
      this.shadows.push(`<path d="${outline}"/>`);
    }
  }

  private get horizon(): number {
    const [x, y, z] = this.view.at;
    return this.project([x, y + 1e6, z]).y;
  }

  /** How bright a side is that faces that way, from 0 to 1. */
  private brightness(normal: Point): number {
    const { sun } = this.light;

    if (!sun) {
      // the camera brings its own light
      return normal[2] > 0.5 ? 0.92 : 0.72;
    }

    const length = Math.hypot(...sun);
    const toSun = -normal.reduce((sum, n, i) => sum + (n * sun[i]) / length, 0);
    return 0.62 + 0.38 * Math.max(0, toSun);
  }

  shade(color: string, normal: Point): string {
    return mix("#101826", color, this.brightness(normal));
  }

  /** A block with straight sides. */
  block(
    color: string,
    [x1, y1, z1]: Point,
    [x2, y2, z2]: Point,
    { top = color, hasShadow = true } = {},
  ) {
    const [cx, cy, cz] = this.view.at;
    const corners: Point[] = [];

    for (const x of [x1, x2]) {
      for (const y of [y1, y2]) {
        for (const z of [z1, z2]) {
          corners.push([x, y, z]);
        }
      }
    }

    if (hasShadow) {
      this.shadow(corners);
    }

    const sides: [boolean, Point, Point[], string][] = [
      [
        cy < y1,
        [0, -1, 0],
        [
          [x1, y1, z1],
          [x2, y1, z1],
          [x2, y1, z2],
          [x1, y1, z2],
        ],
        color,
      ],
      [
        cy > y2,
        [0, 1, 0],
        [
          [x1, y2, z1],
          [x2, y2, z1],
          [x2, y2, z2],
          [x1, y2, z2],
        ],
        color,
      ],
      [
        cx < x1,
        [-1, 0, 0],
        [
          [x1, y1, z1],
          [x1, y2, z1],
          [x1, y2, z2],
          [x1, y1, z2],
        ],
        color,
      ],
      [
        cx > x2,
        [1, 0, 0],
        [
          [x2, y1, z1],
          [x2, y2, z1],
          [x2, y2, z2],
          [x2, y1, z2],
        ],
        color,
      ],
      [
        cz > z2,
        [0, 0, 1],
        [
          [x1, y1, z2],
          [x2, y1, z2],
          [x2, y2, z2],
          [x1, y2, z2],
        ],
        top,
      ],
    ];

    for (const [isVisible, normal, points, side] of sides) {
      if (isVisible) {
        this.face(this.shade(side, normal), points);
      }
    }
  }

  /** Something round and leafy, such as a bush or the top of a tree. */
  leaves(color: string, center: Point, size: number, seed: number) {
    const next = dice(seed);
    const { scale } = this.project(center);
    const depth = this.distance(center);
    const base = this.faded(color, depth);
    const parts: string[] = [];

    for (let i = 0; i < 16; i++) {
      const angle = (i / 16) * 2 * Math.PI + next();
      const away = size * (0.35 + 0.4 * next()) * (i % 4 ? 1 : 0.2);
      const point: Point = [
        center[0] + Math.cos(angle) * away,
        center[1],
        center[2] + Math.sin(angle) * away * 0.8,
      ];
      const { x, y } = this.project(point);
      const height = (point[2] - center[2]) / size;
      const tone = mix(
        mix("#0d1f1a", base, 0.72),
        mix(base, "#f4f7c8", 0.22),
        0.5 + height * 0.7 + (next() - 0.5) * 0.25,
      );
      parts.push(
        `<circle cx="${x}" cy="${y}" r="${round(size * scale * (0.34 + 0.16 * next()))}" fill="${tone}"/>`,
      );
    }

    this.shadow(
      Array.from({ length: 12 }, (_, i): Point => {
        const angle = (i / 12) * 2 * Math.PI;
        return [
          center[0] + Math.cos(angle) * size * 0.95,
          center[1] + Math.sin(angle) * size * 0.95,
          center[2],
        ];
      }),
    );
    this.add(depth, `<g>${parts.join("")}</g>`);
  }

  tree(color: string, [x, y]: Place, height: number, seed: number) {
    const size = height * 0.3;
    this.block("#6b4a35", [x - 0.12, y - 0.12, 0], [x + 0.12, y + 0.12, 1.6], {
      hasShadow: false,
    });
    this.leaves(color, [x, y, height - size], size, seed);
    this.leaves(
      color,
      [x - size * 0.6, y + 0.1, height - size * 1.7],
      size * 0.8,
      seed + 1,
    );
    this.leaves(
      color,
      [x + size * 0.6, y - 0.1, height - size * 1.8],
      size * 0.85,
      seed + 2,
    );
  }

  /** The finished picture, or a part of it, with something drawn on top. */
  toString(part: Box = [0, 0, 1, 1], width = WIDTH, more = ""): string {
    const { sky, tint, isInfrared } = this.light;
    const view = [
      part[0] * WIDTH,
      part[1] * HEIGHT,
      (part[2] - part[0]) * WIDTH,
      (part[3] - part[1]) * HEIGHT,
    ].map(round);
    const shapes = [...this.shapes].sort((a, b) => b.depth - a.depth);
    const [near, far] = this.light.fading.map(
      (distance) =>
        this.project([this.view.at[0], this.view.at[1] + distance, 0]).y /
        HEIGHT,
    );
    const all = `x="0" y="0" width="${WIDTH}" height="${HEIGHT}"`;

    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${view.join(" ")}" width="${width}" height="${round((width * view[3]) / view[2])}">
<defs>
<linearGradient id="sky" x2="0" y2="${this.horizon / HEIGHT}"><stop stop-color="${sky}"/><stop offset="1" stop-color="${this.light.haze}"/></linearGradient>
<linearGradient id="fog" x2="0" y2="1"><stop offset="${far}" stop-color="${this.light.haze}"/><stop offset="${near}" stop-color="${this.light.haze}" stop-opacity="0"/></linearGradient>
<radialGradient id="corners" r=".75"><stop offset=".55" stop-opacity="0"/><stop offset="1" stop-opacity="${isInfrared ? 0.75 : 0.3}"/></radialGradient>
<clipPath id="ground"><rect y="${this.horizon}" width="${WIDTH}" height="${HEIGHT}"/></clipPath>
<filter id="soft" x="-5%" y="-5%" width="110%" height="110%"><feGaussianBlur stdDeviation="2.5"/></filter>
<filter id="gray"><feColorMatrix type="saturate" values="0.06"/></filter>
</defs>
<g id="all" ${isInfrared ? 'filter="url(#gray)"' : ""}>
<rect ${all} fill="url(#sky)"/>
${this.ground.join("\n")}
<rect ${all} fill="url(#fog)" clip-path="url(#ground)"/>
<g opacity=".3" fill="#0b1524" filter="url(#soft)">${this.shadows.join("")}</g>
${shapes.map(({ svg }) => svg).join("\n")}
${tint ? `<rect ${all} fill="${tint[0]}" opacity="${tint[1]}"/>` : ""}
<rect ${all} fill="url(#corners)"/>
</g>
${more}
</svg>`;
  }
}

/** The smallest shape without dents around some places. */
function around(places: Place[]): Place[] {
  const sorted = [...places].sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const turn = (o: Place, a: Place, b: Place) =>
    (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const half = (list: Place[]) => {
    const hull: Place[] = [];

    for (const place of list) {
      while (
        hull.length > 1 &&
        turn(hull[hull.length - 2], hull[hull.length - 1], place) <= 0
      ) {
        hull.pop();
      }

      hull.push(place);
    }

    return hull.slice(0, -1);
  };

  return [...half(sorted), ...half([...sorted].reverse())];
}

/* ---------- people, animals and cars ---------- */

export type Person = {
  at: Place;
  /** Which way they go in the picture: to the left, to the right, or neither. */
  facing?: -1 | 0 | 1;
  /** Which part of a step they're in, from 0 to 1. Without it, they stand. */
  step?: number;
  height?: number;
  skin?: string;
  hair?: string;
  shirt?: string;
  trousers?: string;
  /** Turned away from the camera. */
  isGoing?: boolean;
  carries?: "parcel" | "bag";
};

/** Draw somebody. Returns the box around them, as shares of the picture. */
export function drawPerson(
  drawing: Drawing,
  {
    at: [x, y],
    facing = 0,
    step,
    height = 1.75,
    skin = "#d9a07a",
    hair = "#3a2a22",
    shirt = "#3e7cb1",
    trousers = "#2f3b52",
    isGoing = false,
    carries,
  }: Person,
): Box {
  const feet = drawing.project([x, y, 0]);
  const top = drawing.project([x, y, height]);
  const { scale } = drawing.project([x, y, height / 2]);
  // a camera from above sees people a little shorter
  const up = [(top.x - feet.x) / height, (top.y - feet.y) / height];
  const at = (side: number, z: number): Place => [
    round(feet.x + side * scale + up[0] * z),
    round(feet.y + up[1] * z),
  ];
  const k = height / 1.75;
  const line = (color: string, width: number, ...points: Place[]) =>
    `<path d="M${points.map((point) => point.join(" ")).join("L")}" fill="none" stroke="${color}" stroke-width="${round(width * scale * k)}" stroke-linecap="round" stroke-linejoin="round"/>`;
  const dot = (color: string, r: number, [px, py]: Place) =>
    `<circle cx="${px}" cy="${py}" r="${round(r * scale * k)}" fill="${color}"/>`;

  const phase = step === undefined ? 0 : Math.sin(step * 2 * Math.PI);
  const lift = step === undefined ? 0 : Math.cos(step * 2 * Math.PI);
  // sideways the legs swing, towards the camera they come up
  const swing = facing === 0 ? 0.05 : 0.3;
  const dark = (color: string) => mix(color, "#0b1220", 0.28);
  const hip = 0.88 * k;
  const shoulder = 1.42 * k;
  const parts: string[] = [];

  const leg = (side: -1 | 1, color: string) => {
    const move = phase * side;
    const raised = Math.max(0, lift * side) * (step === undefined ? 0 : 0.14);
    const foot = at(
      side * (facing === 0 ? 0.11 : 0.03) + facing * move * swing,
      raised + 0.05,
    );
    const knee = at(
      side * (facing === 0 ? 0.1 : 0.03) +
        facing * (move * swing * 0.55 + 0.05),
      0.47 * k + raised * 0.7,
    );
    parts.push(
      line(color, 0.17, at(side * 0.07, hip), knee, foot),
      line(
        "#20242c",
        0.12,
        foot,
        at(
          side * (facing === 0 ? 0.12 : 0.03) + facing * (move * swing + 0.1),
          raised + 0.03,
        ),
      ),
    );
  };
  const arm = (side: -1 | 1, color: string) => {
    const move = -phase * side;
    const isHolding = carries === "parcel";
    const hand = isHolding
      ? at(side * 0.14 + facing * 0.24, 1.02 * k)
      : at(
          side * (facing === 0 ? 0.27 : 0.1) + facing * move * 0.24,
          0.86 * k + Math.abs(move) * 0.05,
        );
    const elbow = isHolding
      ? at(side * 0.27 + facing * 0.04, 1.1 * k)
      : at(
          side * (facing === 0 ? 0.27 : 0.13) + facing * move * 0.08,
          1.13 * k,
        );
    parts.push(
      line(color, 0.115, at(side * 0.19, shoulder - 0.05), elbow, hand),
      dot(skin, 0.055, hand),
    );
  };

  const behind = facing === 0 ? -1 : (-facing as -1 | 1);
  const front = -behind as -1 | 1;
  arm(behind, dark(shirt));
  leg(behind, dark(trousers));
  leg(front, trousers);

  parts.push(
    line(dark(skin), 0.1, at(0, shoulder), at(facing * 0.01, 1.54 * k)),
  );

  const torso = [
    at(-0.21, shoulder),
    at(0.21, shoulder),
    at(0.17, hip - 0.04),
    at(-0.17, hip - 0.04),
  ];
  parts.push(
    `<path d="M${torso.map((point) => point.join(" ")).join("L")}Z" fill="${shirt}" stroke="${shirt}" stroke-width="${round(0.1 * scale * k)}" stroke-linejoin="round"/>`,
  );

  if (carries === "bag") {
    const [bx, by] = at(facing * -0.2, 1.18 * k);
    parts.push(
      `<rect x="${round(bx - 0.13 * scale)}" y="${round(by - 0.22 * scale)}" width="${round(0.26 * scale)}" height="${round(0.42 * scale)}" rx="${round(0.07 * scale)}" fill="#8a4b32"/>`,
    );
  }

  arm(front, facing === 0 ? shirt : mix(shirt, "#ffffff", 0.08));

  if (carries === "parcel" && !isGoing) {
    const [px, py] = at(facing * 0.26, 1.12 * k);
    const [w, h] = [0.42 * scale, 0.3 * scale];
    parts.push(
      `<rect x="${round(px - w / 2)}" y="${round(py - h / 2)}" width="${round(w)}" height="${round(h)}" rx="${round(0.02 * scale)}" fill="#c99a62"/>`,
      `<rect x="${round(px - w * 0.08)}" y="${round(py - h / 2)}" width="${round(w * 0.16)}" height="${round(h)}" fill="#e3c497"/>`,
    );
  }

  const head = at(facing * 0.02, 1.6 * k);
  parts.push(dot(skin, 0.125, head));

  // from behind, there's only hair
  if (isGoing) {
    parts.push(dot(hair, 0.132, at(0, 1.62 * k)));
  } else {
    const [hx, hy] = head;
    const r = 0.135 * scale * k;
    const tilt = facing * -22;
    parts.push(
      `<path d="M${round(hx - r)} ${round(hy)}A${round(r)} ${round(r)} 0 0 1 ${round(hx + r)} ${round(hy)}Q${round(hx)} ${round(hy - r * 0.75)} ${round(hx - r)} ${round(hy)}Z" fill="${hair}" transform="rotate(${tilt} ${hx} ${hy})"/>`,
    );
  }

  const half = 0.28 * k;
  drawing.shadow([
    [x - half * 0.7, y, 0],
    [x + half * 0.7, y, 0],
    [x - half * 0.8, y, shoulder],
    [x + half * 0.8, y, shoulder],
    [x, y, height],
  ]);
  drawing.add(
    drawing.distance([x, y, height / 2]) - 0.3,
    `<ellipse cx="${feet.x}" cy="${feet.y}" rx="${round(0.27 * scale)}" ry="${round(0.09 * scale)}" fill="#0b1524" opacity=".28"/>${parts.join("")}`,
  );

  const wide = facing === 0 ? 0.36 : 0.42;
  return boxOf([
    [feet.x - wide * scale, top.y - 0.03 * scale],
    [feet.x + wide * scale, feet.y + 0.07 * scale],
  ]);
}

export type Animal = {
  at: Place;
  facing: -1 | 1;
  step?: number;
  color?: string;
  isCat?: boolean;
};

export function drawAnimal(
  drawing: Drawing,
  { at: [x, y], facing, step = 0, color = "#b9793f", isCat = false }: Animal,
): Box {
  const size = isCat ? 0.55 : 1;
  const feet = drawing.project([x, y, 0]);
  const { scale } = drawing.project([x, y, 0.3]);
  const at = (side: number, z: number): Place => [
    round(feet.x + facing * side * size * scale),
    round(feet.y - z * size * scale * 0.92),
  ];
  const line = (tone: string, width: number, ...points: Place[]) =>
    `<path d="M${points.map((point) => point.join(" ")).join("L")}" fill="none" stroke="${tone}" stroke-width="${round(width * size * scale)}" stroke-linecap="round" stroke-linejoin="round"/>`;
  const swing = Math.sin(step * 2 * Math.PI) * 0.12;
  const dark = mix(color, "#0b1220", 0.3);
  const parts = [
    line(dark, 0.09, at(-0.3, 0.4), at(-0.32 + swing, 0.03)),
    line(dark, 0.09, at(0.26, 0.4), at(0.26 - swing, 0.03)),
    line(
      color,
      0.07,
      at(-0.38, 0.52),
      at(-0.55, isCat ? 0.8 : 0.72),
      at(-0.6, isCat ? 1 : 0.78),
    ),
    line(color, 0.27, at(-0.3, 0.5), at(0.26, 0.52)),
    line(color, 0.1, at(-0.34, 0.4), at(-0.34 - swing, 0.03)),
    line(color, 0.1, at(0.3, 0.4), at(0.31 + swing, 0.03)),
    line(color, 0.17, at(0.3, 0.55), at(0.44, 0.76)),
    line(color, 0.2, at(0.45, 0.79), at(0.52, 0.78)),
    line(color, 0.11, at(0.55, 0.75), at(isCat ? 0.58 : 0.7, 0.73)),
    // ears
    line(dark, 0.07, at(0.4, 0.86), at(0.36, isCat ? 0.98 : 0.76)),
  ];

  drawing.add(
    drawing.distance([x, y, 0.3]) - 0.2,
    `<ellipse cx="${feet.x}" cy="${feet.y}" rx="${round(0.5 * size * scale)}" ry="${round(0.12 * size * scale)}" fill="#0b1524" opacity=".28"/>${parts.join("")}`,
  );
  return boxOf([at(-0.68 * facing, 1.02), at(0.8 * facing, -0.06)]);
}

export type Car = {
  /** The middle of the car. */
  at: Place;
  /** Which way it is parked: along x (to the right) or along y (away). */
  along: "x" | "y";
  color?: string;
  isReversed?: boolean;
  hasLightsOn?: boolean;
};

/** The side of a car: how far from its rear, and how high. */
const SIDE: Place[] = [
  [0, 0.35],
  [0, 0.86],
  [0.12, 0.98],
  [0.62, 1.4],
  [1.0, 1.5],
  [2.15, 1.49],
  [2.95, 1.0],
  [4.05, 0.84],
  [4.25, 0.62],
  [4.25, 0.35],
];
const WINDOWS: Place[][] = [
  [
    [0.72, 1.36],
    [1.45, 1.42],
    [1.45, 1.0],
    [0.42, 0.99],
  ],
  [
    [1.55, 1.42],
    [2.12, 1.4],
    [2.76, 1.0],
    [1.55, 1.0],
  ],
];
const LENGTH = 4.25;
const HALF = 0.88;

export function drawCar(
  drawing: Drawing,
  {
    at: [cx, cy],
    along,
    color = "#b8404a",
    isReversed = false,
    hasLightsOn = false,
  }: Car,
): Box {
  const direction = isReversed ? -1 : 1;
  const place = (length: number, side: number, z: number): Point => {
    const l = (length - LENGTH / 2) * direction;
    return along === "x" ? [cx + l, cy + side, z] : [cx + side, cy + l, z];
  };
  const normal = (l: number, s: number, up: number): Point =>
    along === "x" ? [l * direction, s, up] : [s, l * direction, up];
  const all: Point[] = [];
  const glass = "#22303f";

  // which side the camera sees, if any
  const near = [-HALF, HALF].find((side) =>
    drawing.isFacing(place(LENGTH / 2, side, 0.7), normal(0, side, 0)),
  );

  SIDE.forEach(([l1, z1], i) => {
    const [l2, z2] = SIDE[(i + 1) % SIDE.length];
    const strip = [
      place(l1, -HALF, z1),
      place(l2, -HALF, z2),
      place(l2, HALF, z2),
      place(l1, HALF, z1),
    ];
    all.push(...strip);

    // not the bottom
    if (i === SIDE.length - 1) {
      return;
    }

    const length = Math.hypot(l2 - l1, z2 - z1);
    const facing = normal(-(z2 - z1) / length, 0, (l2 - l1) / length);
    const middle = place((l1 + l2) / 2, 0, (z1 + z2) / 2);

    if (!drawing.isFacing(middle, facing)) {
      return;
    }

    drawing.face(drawing.shade(color, facing), strip);

    // the windscreens
    if (i === 2 || i === 5) {
      const inset = (l: number, z: number, side: number, share: number) =>
        place(
          l + (l1 + l2 - 2 * l) * share,
          side * (HALF - 0.14),
          z + (z1 + z2 - 2 * z) * share,
        );
      drawing.face(
        glass,
        [
          inset(l1, z1, -1, 0.08),
          inset(l2, z2, -1, 0.08),
          inset(l2, z2, 1, 0.08),
          inset(l1, z1, 1, 0.08),
        ],
        { closer: 0.35 },
      );
    }

    // lights at both ends
    if (i === 0 || i === SIDE.length - 2 || i === SIDE.length - 3) {
      const isRear = i === 0;

      if (isRear || i === SIDE.length - 3) {
        for (const side of [-1, 1]) {
          const at = (share: number, s: number) =>
            place(
              l1 + (l2 - l1) * share + (isRear ? -0.01 : 0.01),
              side * s,
              z1 + (z2 - z1) * share,
            );
          drawing.face(
            isRear ? "#d3363b" : hasLightsOn ? "#fff6cf" : "#e8edf2",
            [at(0.5, 0.5), at(0.95, 0.5), at(0.95, 0.82), at(0.5, 0.82)],
            { closer: 0.4 },
          );
        }
      }
    }
  });

  if (near !== undefined) {
    const out = near + Math.sign(near) * 0.005;
    drawing.face(
      drawing.shade(color, normal(0, Math.sign(near), 0)),
      SIDE.map(([l, z]) => place(l, near, z)),
      { closer: 0.1 },
    );

    for (const window of WINDOWS) {
      drawing.face(
        glass,
        window.map(([l, z]) => place(l, out, z)),
        { closer: 0.45 },
      );
    }

    for (const wheel of [0.82, 3.42]) {
      const ring = (radius: number) =>
        Array.from({ length: 20 }, (_, i): Point => {
          const angle = (i / 20) * 2 * Math.PI;
          return place(
            wheel + Math.cos(angle) * radius,
            out,
            0.33 + Math.sin(angle) * radius,
          );
        });
      drawing.face("#171a20", ring(0.35), { closer: 0.5 });
      drawing.face("#aab2bd", ring(0.2), { closer: 0.55 });
    }
  }

  // what can be seen of the wheels at its ends
  for (const [length, side] of [
    [0.55, -0.7],
    [0.55, 0.7],
    [LENGTH - 0.55, -0.7],
    [LENGTH - 0.55, 0.7],
  ]) {
    const corners = [
      [-0.12, 0],
      [0.12, 0],
      [0.12, 0.4],
      [-0.12, 0.4],
    ].map(([s, z]) => place(length, side + s, z));
    drawing.face("#171a20", corners, { closer: -0.5 });
  }

  drawing.shadow(all.map(([x, y, z]): Point => [x, y, Math.max(0, z - 0.3)]));
  const ends = [0.3, LENGTH - 0.3].flatMap((length) =>
    [-HALF, HALF].map((side) => place(length, side, 0)),
  );
  return boxOf(
    [...all, ...ends].map((point): Place => {
      const { x, y } = drawing.project(point);
      return [x, y];
    }),
  );
}

function boxOf(places: Place[]): Box {
  const [xs, ys] = [places.map(([x]) => x), places.map(([, y]) => y)];
  const within = (value: number, size: number) =>
    Math.min(1, Math.max(0, value / size));
  return [
    within(Math.min(...xs), WIDTH),
    within(Math.min(...ys), HEIGHT),
    within(Math.max(...xs), WIDTH),
    within(Math.max(...ys), HEIGHT),
  ];
}
