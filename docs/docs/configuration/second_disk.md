---
id: second_disk
title: Second Disk
---

import ConfigTabs from "@site/src/components/ConfigTabs";
import TabItem from "@theme/TabItem";
import NavPath from "@site/src/components/NavPath";

The newest recordings are the ones people look at. The older ones take up most of the room, and are hardly ever opened. With a second disk, Frigate records to a small, fast one, such as the SSD in your server, and moves what's older to a large one, such as a hard disk or a NAS.

Nothing else changes: all recordings are where they always were in the app, and you play, export, and delete them the same way, no matter which disk they are on.

## How it works

- **New recordings always go to the first disk**, the one of `/media/frigate`. So a second disk that is slow, asleep, or unplugged never gets in the way of recording.
- **Older ones move by themselves** when they are as old as you choose. Frigate copies a recording, makes sure that the copy is really on the disk, and deletes the original ten minutes later. If the power fails in between, nothing is lost.
- **How long recordings are kept doesn't change.** That's still up to the [recording settings](record.md). When their time is up, they are deleted, on both disks.

For example, let Frigate keep everything for 30 days, and move recordings after 3 days. Then the last 3 days are on the first disk, and the 27 days before that on the second one.

Only recordings move. Snapshots, previews, and exports stay on the first disk.

## Add the disk

1. **Connect the disk to your server and mount it**, for example at `/mnt/disk2`. If it's a new one, format it with a Linux file system such as ext4. Add it to `/etc/fstab`, so that it's also there after a restart of the server.
2. **Add it to Frigate's volumes** in your `docker-compose.yml`:

   ```yaml
   services:
     frigate:
       ...
       volumes:
         - /path/to/your/config:/config
         - /path/to/your/storage:/media/frigate
         - /mnt/disk2:/media/second_disk
   ```

3. **Start the container again** with `docker compose up -d`.
4. **Open <NavPath path="Settings > Global configuration > Second disk" />.** The disk shows up there. Select **Use it**, and then **Save**.

Frigate makes a folder named `recordings` on the disk, and doesn't touch anything else there. You can use the disk for other things, too.

### A NAS or another network drive

Docker can connect to it by itself. This is for NFS, with the address of your NAS and the folder that it shares:

```yaml
services:
  frigate:
    ...
    volumes:
      - second_disk:/media/second_disk

volumes:
  second_disk:
    driver_opts:
      type: nfs
      o: addr=192.168.1.20,rw
      device: :/volume1/frigate
```

And this for SMB, which is what Windows shares use:

```yaml
volumes:
  second_disk:
    driver_opts:
      type: cifs
      o: username=frigate,password=your-password,uid=1000,gid=1000
      device: //192.168.1.20/frigate
```

`uid` and `gid` stand for the user that Frigate runs as, which is `1000` unless you've changed it. An NFS server has to let the same user write, see [network storage](non_root.md#network-storage).

If you run the container with Docker's `user:`, make the folder `recordings` on the disk yourself, and let it belong to that user.

## Settings

| Setting                       | What it does                                                                                                                      |
| ----------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| **Days on the first disk**    | Recordings move when they are this many days old. With `0`, they move within an hour or two.                                      |
| **Only once a day**           | Recordings only move at the hour that you choose, see [below](#let-a-hard-disk-sleep). Without it, they move every hour.          |
| **Limit for the first disk**  | Recordings move earlier if all of them together would take more than this on the first disk.                                      |
| **Limit for the second disk** | The oldest recordings are deleted if all of them together would take more than this on the second disk, even before their time.   |

<ConfigTabs>
<TabItem value="ui">

Navigate to <NavPath path="Settings > Global configuration > Second disk" />.

- Set **Move older recordings** to on
- Set **Folder of the second disk** to `/media/second_disk`
- Set **Days on the first disk** to `7`

</TabItem>
<TabItem value="yaml">

```yaml
second_disk:
  enabled: True
  path: /media/second_disk
  after_days: 7
  # Optional: only move recordings at this hour (default: every hour)
  hour: 3
  # Optional: limits in GB (default: none)
  first_max_gb: 200
  max_gb: 4000
```

</TabItem>
</ConfigTabs>

Changes apply right away, without a restart.

### Let a hard disk sleep

Usually, recordings move every hour, so a hard disk never gets to rest. Turn on **Only once a day**, and choose an hour. For the rest of the day, Frigate leaves the second disk alone, and doesn't even check whether it's there. It only has to wake up when somebody opens an older recording, which takes a few seconds.

When a disk that isn't used goes to sleep is a setting of your server or your NAS.

What isn't kept any longer is then deleted from the second disk once a day, too, right after recordings have moved.

## When a disk gets full

- **The first one:** if it only has room for three more hours of recordings, the oldest ones move earlier, until there is room for six.
- **The second one:** recordings stay on the first disk for longer. As long as that has room, none is deleted before its time.
- **Both:** the oldest recordings of all are deleted before their time is up. The settings page says so, and a notice in <NavPath path="System > Health" /> does, too. Then keep recordings for fewer days, or get a larger disk.

<NavPath path="System > Storage" /> shows what is on both disks, and from which days the recordings are.

## Problems

If there is something wrong with the second disk, Frigate goes on without it. New recordings go to the first disk as always, and older ones move when the second one is back. What's on it can't be played until then, but Frigate doesn't forget it.

The settings page says what's wrong. After a few minutes, there's a notice in <NavPath path="System > Health" /> as well. These are the most common reasons:

- **The second disk isn't there.** Make sure on your server that it's connected and mounted, for example with `findmnt /mnt/disk2`. Then start the container again: a disk that is mounted later doesn't show up in a container that's already running.
- **This folder is on the first disk.** The second one wasn't mounted when the container started, so there's only the empty folder. Mount the disk, and start the container again. Folders of the same storage pool also count as one disk, because they share the same room.
- **Frigate isn't allowed to write to this disk.** The folder `recordings` has to belong to the user that Frigate runs as. On a disk in your server, that's done each time the container starts. On a network drive, it's up to the server that shares it, see [network storage](non_root.md#network-storage).
- **Another Frigate uses this disk.** Each one needs a folder of its own. If it was only your former installation, select **Take it over…**. Frigate then uses the disk, but it doesn't know the recordings that are already there. The media sync in <NavPath path="Settings > Maintenance > Media sync" /> deletes those.

### If the disk is gone for good

Select **It's gone for good…** on the settings page. Frigate then forgets the recordings that were on the disk. If there's a new one in its place, older recordings move there from then on.

## Replace or remove the disk

Always stop the container before you unplug or unmount the disk, because Frigate keeps files on it open.

- **For a larger one:** copy the folder `recordings` to the new disk with everything in it, for example with `cp -a /mnt/disk2/recordings /mnt/disk3/`. The file `frigate.txt` in there tells Frigate that these are its recordings. Then mount the new disk in the place of the old one, and start the container.
- **To mount it somewhere else:** change the folder in the settings. Frigate recognizes the disk, and finds the recordings in the new place.
- **To stop using it:** turn off **Move older recordings**. What's on the disk can still be played, and is deleted when its time is up. After that, you can take the disk away. Frigate doesn't move recordings back to the first disk.

Please don't rename or delete files in the folder `recordings` yourself. If something is left over that doesn't belong to a recording any more, the media sync in <NavPath path="Settings > Maintenance > Media sync" /> finds it, on both disks.

## What it costs

Copying takes about a thousandth of a second of CPU time for each recording of ten seconds. For three cameras that record all day, that's 0.03% of a core.

Frigate copies at no more than 25 MB per second, or four times as fast as your cameras record, and with the lowest priority. So recording, and other programs on your server, come first. Only when the first disk is about to get full, it goes faster.

:::note

This replaces `storage_tiers` in the config file, and the environment variable `COLD_PATH`. If you have used one of them, Frigate takes the folder and the limits from there, unless you choose others in the settings of the second disk.

:::
