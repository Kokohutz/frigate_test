---
id: storage_location
title: Where Footage Is Saved
---

import NavPath from "@site/src/components/NavPath";

Frigate saves the footage of all cameras to one folder. Out of the box, that's `/media/frigate`, the folder that you've connected to the container in your `docker-compose.yml`. You can choose another one in the app, for example on a larger disk.

## Choose the folder

1. Open <NavPath path="System > Storage" />. It says where new footage is saved, and how much is free there.
2. Select **Change folder**. All disks that are connected to the container are listed, with their free space. You can also type another folder.
3. Select **Save**, and then **Restart**. New footage goes to the new folder once Frigate has started again.

Frigate makes a folder named `recordings` there, and doesn't touch anything else. You can use the disk for other things, too.

In the configuration file, it's this line:

```yaml
record:
  path: /media/disk2
```

### What happens with footage that's already saved

It stays where it is. You can play, export, and delete it as before, and Frigate deletes it when its time is up. So if you keep footage for 7 days, all of it is in the new folder after 7 days, and the old one is empty.

Leave the old disk connected until then. While it isn't, its footage can't be played, but Frigate doesn't forget it.

### What stays in the standard folder

Snapshots, previews, exports, and [smooth copies of clips](smooth_motion.md) stay in `/media/frigate`. They are small compared with the recordings.

[The limit in GB](record.md#limiting-how-much-is-kept) counts everything together, no matter which folder it's in.

## Add a disk

A container only sees the folders that you give it. So a new disk has to be connected once:

1. **Connect the disk to your server and mount it**, for example at `/mnt/disk2`. Add it to `/etc/fstab`, so that it's also there after a restart of the server.
2. **Add it to Frigate's volumes** in your `docker-compose.yml`. The part after the colon is the folder that you choose in the app:

   ```yaml
   services:
     frigate:
       ...
       volumes:
         - /path/to/your/config:/config
         - /path/to/your/storage:/media/frigate
         - /mnt/disk2:/media/disk2
   ```

3. **Start the container again** with `docker compose up -d`. The disk is then listed in the app.

For a NAS, see [network drives](second_disk.md#a-nas-or-another-network-drive).

### Move everything instead

If the snapshots, previews, and exports should be on the other disk, too, change the standard folder itself: stop the container, copy everything from the old folder to the new one, and write the new one in front of `:/media/frigate`. This is the only way to move footage that's already saved.

With this project's `docker-compose.local.yml`, that's a setting in the file `.env` next to it:

```bash
FRIGATE_MEDIA=/mnt/disk2/frigate
```

## If the disk is missing

Frigate never stops recording because of the folder:

- **When Frigate starts and can't use the folder**, footage goes to the standard folder. The app tells you, and <NavPath path="System > Storage" /> says what's wrong. Once the disk is back, restart Frigate.
- **When the disk fails while Frigate runs**, footage goes to the standard folder, too. Frigate tries the disk again every five minutes, and goes back to it by itself.

Frigate recognizes its disk by a small file in the folder `recordings`. So if the disk isn't mounted, it doesn't fill the empty folder in its place without telling you.

## Two disks

If you'd like new footage on a fast disk and older footage on a large one, use a [second disk](second_disk.md). Frigate then moves footage by itself. Both can be combined, as long as they are two different folders.
