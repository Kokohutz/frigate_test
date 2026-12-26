import axios from "axios";

/** What the server says about why a request failed, or what the browser says. */
export function getErrorMessage(error: unknown): string {
  if (axios.isAxiosError(error)) {
    const { message, detail } = error.response?.data ?? {};
    const text = message || detail;

    if (typeof text === "string") {
      return text;
    }
  }

  return error instanceof Error ? error.message : String(error);
}
