/**
 * Messages are on top of everything, so somebody can use their buttons while a
 * dialog is open. That shouldn't close it.
 *
 * @param onInteractOutside - What else is done about clicks outside of it.
 */
export function exceptToasts<E extends Event>(
  onInteractOutside?: (event: E) => void,
) {
  return (event: E) => {
    if (
      event.target instanceof Element &&
      event.target.closest("[data-sonner-toaster]")
    ) {
      event.preventDefault();
    }

    onInteractOutside?.(event);
  };
}
