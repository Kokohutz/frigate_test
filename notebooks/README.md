# Notebooks

## YOLO-NAS Pretrained

You can build and download a compatible model with pre-trained weights using [Google Colab](https://colab.research.google.com/github/blakeblackshear/frigate/blob/dev/notebooks/YOLO_NAS_Pretrained_Export.ipynb).

> [!WARNING]  
> The pre-trained YOLO-NAS weights from DeciAI are subject to their license and can't be used commercially. For more information, see: https://docs.deci.ai/super-gradients/latest/LICENSE.YOLONAS.html

The input image size in this notebook is set to 320x320. This results in lower CPU usage and faster inference times without impacting performance in most cases due to the way Frigate crops video frames to areas of interest before running detection. The notebook and config can be updated to 640x640 if desired. By default, YOLO_NAS_S is built with YOLO_NAS_M and YOLO_NAS_L sizes also being available for export.

## Sharper pictures when zooming in

[`sharp_zoom/train.py`](sharp_zoom/train.py) trains the small network that viewing devices use to draw an enlarged part of a picture sharper, and writes it to `web/src/lib/sharp-zoom/network.ts`. It needs no GPU: the current network took an hour and a half on a computer with four CPU cores.

[`sharp_zoom/CREDITS.md`](sharp_zoom/CREDITS.md) lists the photos that it has learned from, all of them licensed under CC BY 2.0. Only use photos whose license allows that, and name their photographers there.
