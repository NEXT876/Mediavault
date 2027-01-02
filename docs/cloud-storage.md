# Cloud storage with rclone

A cloud folder mounted with `rclone mount` works like any local folder.
MediaVault never reads a whole video for indexing: the duplicate hash uses
only the first and last MiB, and the thumbnail a single frame at about two
seconds. Once cached in `~/.mediavault/thumbs`, the original is not touched
again until you play it. With a mount like this, a scan downloads only a few
MB per video:

```bash
rclone mount remote:Media ~/Cloud --vfs-cache-mode full --vfs-cache-max-size 20G --vfs-read-chunk-size 8M --buffer-size 0 --dir-cache-time 1h
```

- `--vfs-cache-mode full` caches only the chunks that were read, not whole files
- `--vfs-read-chunk-size 8M --buffer-size 0` prevents large read-ahead during
  the thumbnail scan
- `--vfs-cache-max-size` caps the local space used by watched videos
- Images are read in full for their thumbnail (usually small, so harmless)
- File managers such as Nautilus or Dolphin create their own thumbnails and
  download far more; turn those off for network or FUSE folders
- After the first scan, `du -sh ~/.cache/rclone/vfs` shows how much was
  actually downloaded

## Two-way sync

A config can name an rclone remote (for example `mega:Media`). "Ordner
synchronisieren" then runs `rclone bisync` with `--size-only`, shows what
would be copied or deleted, and asks before it starts. The phone data
(`_MediaVault/`) that the app updates afterwards is synced without asking.
rclone must be
installed. Before the first run of a folder and remote pair, run
`rclone bisync <remote> <folder> --resync` once by hand.
