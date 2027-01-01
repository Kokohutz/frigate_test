/** The programs that run on the GPU to enlarge a picture. */

/** Numbers in and out of a layer come four at a time, as the colors of a texture. */
const PER_TEXTURE = 4;
const LUMA = "const vec3 LUMA = vec3(0.299, 0.587, 0.114);";

/** One triangle that covers everything. */
export const COVER = `#version 300 es
void main() {
  gl_Position = vec4(vec2(gl_VertexID & 1, gl_VertexID >> 1) * 4.0 - 1.0, 0.0, 1.0);
}`;

const range = (count: number) => [...Array(count).keys()];

/** The neighbors of a pixel, in the order of the weights. */
const NEIGHBORS = range(9).map(
  (k) => `ivec2(${(k % 3) - 1}, ${((k / 3) | 0) - 1})`,
);

/** What all layers have in common: where the weights are, and where the results go. */
const layer = (weights: number, outputs: number) => `#version 300 es
precision mediump float;
precision highp int;
layout(std140) uniform Weights {
  vec4 w[${weights}];
  vec4 bias[${outputs}];
};
${range(outputs)
  .map((o) => `layout(location = ${o}) out vec4 out${o};`)
  .join("\n")}
`;

/** Reads the brightness of the picture around a pixel, also beyond its edges. */
const BRIGHTNESS = `${LUMA}
uniform sampler2D picture;
uniform ivec2 origin;
uniform ivec2 last;
float brightness(ivec2 offset) {
  ivec2 place = clamp(ivec2(gl_FragCoord.xy) + origin + offset, ivec2(0), last);
  return dot(texelFetch(picture, place, 0).rgb, LUMA);
}
`;

/** From the brightness of the picture to the first features. */
export function firstLayer(channels: number): string {
  const outputs = channels / PER_TEXTURE;

  return `${layer(9 * outputs, outputs)}${BRIGHTNESS}
void main() {
  float v;
${range(outputs)
  .map((o) => `  out${o} = bias[${o}];`)
  .join("\n")}
${NEIGHBORS.map(
  (neighbor, k) => `  v = brightness(${neighbor});
${range(outputs)
  .map((o) => `  out${o} += w[${k * outputs + o}] * v;`)
  .join("\n")}`,
).join("\n")}
}`;
}

/** Adds up what the neighbors in all textures contribute. */
const contributions = (inputs: number, outputs: number, goal: string) =>
  range(inputs)
    .flatMap((i) =>
      NEIGHBORS.map((neighbor, k) => {
        const first = (i * 9 + k) * outputs * PER_TEXTURE;
        const sums = range(outputs).map((o) => {
          const at = first + o * PER_TEXTURE;
          return `  ${goal}${goal === "out" ? o : ""} += w[${at}] * v.x + w[${at + 1}] * v.y + w[${at + 2}] * v.z + w[${at + 3}] * v.w;`;
        });
        return `  v = texelFetch(features[${i}], ivec2(gl_FragCoord.xy) + ${neighbor}, 0);
${sums.join("\n")}`;
      }),
    )
    .join("\n");

/** From features to features. */
export function middleLayer(channels: number): string {
  const textures = channels / PER_TEXTURE;

  return `${layer(textures * 9 * textures * PER_TEXTURE, textures)}
uniform sampler2D features[${textures}];
void main() {
  vec4 v;
${range(textures)
  .map((o) => `  out${o} = bias[${o}];`)
  .join("\n")}
${contributions(textures, textures, "out")}
}`;
}

/**
 * From features to the brightness of four pixels for each one of the picture. The network
 * only knows how they differ from the simple way of doing it.
 */
export function lastLayer(channels: number): string {
  const textures = channels / PER_TEXTURE;

  return `${layer(textures * 9 * PER_TEXTURE, 1)}${BRIGHTNESS}
uniform sampler2D features[${textures}];
void main() {
  vec4 v;
  vec4 change = bias[0];
${contributions(textures, 1, "change")}
  float left = brightness(ivec2(-1, 0)), middle = brightness(ivec2(0)), right = brightness(ivec2(1, 0));
  float above = brightness(ivec2(0, -1)), below = brightness(ivec2(0, 1));
  vec4 corners = vec4(
    brightness(ivec2(-1, -1)), brightness(ivec2(1, -1)),
    brightness(ivec2(-1, 1)), brightness(ivec2(1, 1))
  );
  out0 = 0.5625 * middle + 0.0625 * corners
    + 0.1875 * (vec4(left, right, left, right) + vec4(above, above, below, below))
    + change;
}`;
}

/**
 * Draws the result at the size it's shown at.
 *
 * @param isSmart Whether the network has made the brightness twice as large before
 */
export const finish = (isSmart: boolean) => `#version 300 es
precision highp float;
precision highp int;
${LUMA}
/** How much sharper than smooth edges are drawn. */
const float SHARPNESS = ${isSmart ? "1.25" : "0.9"};
/** How far they may go beyond what's around them. */
const float SWING = ${isSmart ? "0.03" : "0.04"};
uniform sampler2D picture;
uniform vec2 pictureSize;
/** The part of the picture to draw, and the size of the result. */
uniform vec4 part;
uniform vec2 size;
${
  isSmart
    ? `uniform sampler2D larger;
/** Where in the picture that begins. */
uniform vec2 origin;
const float DETAIL = 2.0;
float brightness(ivec2 place) {
  return texelFetch(larger, place >> 1, 0)[(place.x & 1) + 2 * (place.y & 1)];
}`
    : `const vec2 origin = vec2(0.0);
const float DETAIL = 1.0;
float brightness(ivec2 place) {
  return dot(texelFetch(picture, clamp(place, ivec2(0), ivec2(pictureSize) - 1), 0).rgb, LUMA);
}`
}
out vec4 color;

/** How much the pixels at -1, 0, 1 and 2 count for a place between 0 and 1. */
vec4 cubic(float t) {
  vec4 d = vec4(1.0 + t, t, 1.0 - t, 2.0 - t);
  const float a = -SHARPNESS;
  vec2 far = ((a * d.xw - 5.0 * a) * d.xw + 8.0 * a) * d.xw - 4.0 * a;
  vec2 near = ((a + 2.0) * d.yz - (a + 3.0)) * d.yz * d.yz + 1.0;
  return vec4(far.x, near, far.y);
}

void main() {
  vec2 place = part.xy + vec2(gl_FragCoord.x, size.y - gl_FragCoord.y) / size * part.zw;
  vec2 fine = (place - origin) * DETAIL - 0.5;
  ivec2 base = ivec2(floor(fine));
  vec4 across = cubic(fract(fine.x)), down = cubic(fract(fine.y));
  float sum = 0.0, low = 1.0, high = 0.0;

  for (int y = 0; y < 4; y++) {
    vec4 row = vec4(
      brightness(base + ivec2(-1, y - 1)), brightness(base + ivec2(0, y - 1)),
      brightness(base + ivec2(1, y - 1)), brightness(base + ivec2(2, y - 1))
    );
    sum += dot(row, across) * down[y];

    if (y == 1 || y == 2) {
      low = min(low, min(row.y, row.z));
      high = max(high, max(row.y, row.z));
    }
  }

  // cameras send colors with fewer details anyway
  vec4 plain = texture(picture, place / pictureSize);
  float change = clamp(sum, low - SWING, high + SWING) - dot(plain.rgb, LUMA);
  // where there's nothing to read, what lies below has to stay in sight
  color = vec4(plain.rgb + change, 1.0) * plain.a;
}`;
