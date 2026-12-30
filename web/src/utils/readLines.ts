/**
 * Read an answer that is one piece of JSON per line, while it's still coming in.
 *
 * Safari can't loop over a stream, so this asks for each part.
 */
export async function* readLines<Line>(
  body: ReadableStream<Uint8Array>,
): AsyncGenerator<Line> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let rest = "";

  for (;;) {
    const { done, value } = await reader.read();

    if (done) {
      return;
    }

    const lines = (rest + decoder.decode(value, { stream: true })).split("\n");
    rest = lines.pop() ?? "";

    for (const line of lines) {
      yield JSON.parse(line) as Line;
    }
  }
}
