/** @throws An error if there's no such file */
export async function fetchFile(url: string): Promise<ArrayBuffer> {
  const response = await fetch(url);

  if (!response.ok) {
    throw new Error(`${url} answered with ${response.status}`);
  }

  return response.arrayBuffer();
}
