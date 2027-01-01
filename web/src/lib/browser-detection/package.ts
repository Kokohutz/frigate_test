/**
 * Take apart what the server has packed: the length of a header, the header as JSON, and
 * then one file after the other.
 *
 * @returns The header, and what cuts off the next file
 */
export function openPackage<Header>(message: ArrayBuffer): {
  header: Header;
  take: (size: number) => Uint8Array;
} {
  const length = new DataView(message).getUint32(0, true);
  let position = 4 + length;

  return {
    header: JSON.parse(
      new TextDecoder().decode(new Uint8Array(message, 4, length)),
    ),
    take: (size) => {
      const file = new Uint8Array(message, position, size);
      position += size;
      return file;
    },
  };
}
