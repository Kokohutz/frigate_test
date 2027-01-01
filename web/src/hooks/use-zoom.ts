import { useContext } from "react";
import { Context, ReactZoomPanPinchContext } from "react-zoom-pan-pinch";

/** What moves and magnifies the picture that this is in, null if nothing does. */
export function useZoom(): ReactZoomPanPinchContext | null {
  // its type doesn't tell that there may be none
  return useContext(Context) as ReactZoomPanPinchContext | null;
}
