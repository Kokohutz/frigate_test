/** How much alike the numbers are that describe two pictures, 1 for the same picture. */
export function likeness(a: Float32Array, b: Float32Array): number {
  let product = 0;
  let squaresOfA = 0;
  let squaresOfB = 0;

  for (let i = 0; i < a.length; i++) {
    product += a[i] * b[i];
    squaresOfA += a[i] ** 2;
    squaresOfB += b[i] ** 2;
  }

  return product / Math.max(Math.sqrt(squaresOfA * squaresOfB), 1e-6);
}
