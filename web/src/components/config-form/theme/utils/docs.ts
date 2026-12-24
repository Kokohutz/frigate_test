/**
 * Finds the documentation of a field. In the keys of `fieldDocs`, a "*" at the
 * start stands for a name that the user has chosen, such as the one of a
 * provider.
 */
export function getFieldDocs(
  fieldDocs: Record<string, string> | undefined,
  key: string,
): string | undefined {
  return fieldDocs?.[key] ?? fieldDocs?.[key.replace(/^[^.]+/, "*")];
}
