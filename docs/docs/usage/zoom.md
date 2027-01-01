---
id: zoom
title: Zoom
---

Zoom into the live view or a recording to see what's small or far away. The device that shows it **draws that part sharper**, and **looks for people and things in it** that are too small to be found in the whole picture.

This works with every camera, because the camera itself doesn't move. You see a part of the picture that it sends anyway, and your server has nothing to do for it.

## Zoom in

|                             | On a computer           | On a phone or tablet  |
| --------------------------- | ----------------------- | --------------------- |
| Zoom                        | Turn the mouse wheel    | Use two fingers       |
| Move around                 | Drag the picture        | Use one finger        |
| See the whole picture again | Click the small picture | Tap the small picture |

The small picture is there while you're zoomed in. It shows everything that the camera sees, with a frame around your part of it. Next to it is how much that part is enlarged, which is up to 8 times.

You can zoom in on the page of a camera, in [History](/usage/history), and in the details of an object in [Explore](/usage/explore).

**[Auto zoom](/configuration/browser_detection#auto-zoom)** does it by itself: it zooms in on whoever moves, and follows them. The [auto view](/usage/auto_view) can do that with each camera that comes to the front.

## Sharper {#sharper}

Browsers enlarge a picture by blending its pixels, which makes it blurry. Here, a small neural network draws it. From photos, it has learned how edges looked before a camera made them small and compressed them, so outlines become clean again.

- **It doesn't make anything up.** The network has learned to come as close to the real picture as possible, not to add what might look good. It never touches colors. A face or a license plate that isn't readable stays unreadable.
- **It's only for looking.** Recordings, snapshots, downloads, and exports stay as the camera has sent them.

To compare, turn off **Sharper** next to the small picture. Your device remembers that.

In a test with photos of which the original is known, made as small as a stream with 640 × 360 pixels and enlarged 3 times, the result was closer to the original than what browsers make of it. In the parts with fine details, the error was about a quarter smaller. The photos that the network has learned from are free to use. In the source code, `notebooks/sharp_zoom/CREDITS.md` names the photographers.

### What a device needs for it

It needs a GPU that the browser can use. WebGL 2 is enough for this, which nearly all phones, tablets, and computers have, also those that can't [detect objects on their GPU](/configuration/browser_detection).

Your device measures how long its GPU takes, and uses it for at most half of the time. If it's too slow for the network, it sharpens the edges in a simpler way. If that's too much as well, the picture stays as it is, and **Sharper** isn't there. It tries again after a minute, and then less and less often.

Videos that are shown with [60 FPS](/configuration/smooth_motion) can be sharper at the same time, but leave less of the GPU for it.

If the browser tab crashes while this runs, Frigate turns it off on this device, so that it doesn't happen again and again. Turn on **Sharper** to try it once more.

## A closer look at your part {#closer-look}

A device that [detects objects](/configuration/browser_detection) makes each picture smaller before it looks at it, or it couldn't keep up. People who are far away get lost in that. When you zoom in, it also looks at your part of the picture on its own, where they are larger. It goes on looking at the whole picture as well, so you don't miss what happens elsewhere.

This is how many of the people in the enlarged part were found in 30 pictures of busy streets, with boxes that were at least 60% certain:

| Stream of the camera | Enlarged  | With a GPU          | Without a GPU       |
| -------------------- | --------- | ------------------- | ------------------- |
| 640 × 360 pixels     | 2.5 times | 71%, instead of 57% | 40%, instead of 32% |
| 1280 × 720 pixels    | 4 times   | 78%, instead of 55% | 49%, instead of 45% |

With a GPU, there were more wrong boxes as well, 29 instead of 12 in the first row and 31 instead of 14 in the second. That's for single pictures. In a video, something has to be found at least twice before it gets a box.

If you stop a recording, its picture gets the closest look of all, because there's time for it.

## Where the most detail comes from {#detail}

Nothing can bring back what the video doesn't contain. So what you see depends most of all on which stream is playing:

- **On the page of a camera**, **Auto** starts with the first stream in the list, which should be [the one with the most detail](/configuration/live#setting-streams-for-live-ui). A slow connection or a browser that can't play it gets a smaller one.
- **In recordings**, choose the quality **Original**, if there's a choice. There is one for cameras that also [record a smaller stream](/configuration/record#sub-stream-recording).
- **In the auto view**, a camera gets [its best stream](/usage/auto_view#detail) when it comes to the front.
