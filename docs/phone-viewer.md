# Phone viewer

An installable web app for iPhone and iPad in the look of the desktop app:
browse a library's images and videos, open them fullscreen, see and set
scores (rating 1–5 or an exact score), search by title or group, pick at random
(Ansicht, Alles, each also as Smart, and Aus Gruppen, as on the PC), spin the wheel of fortune with the saved wheel
lists and groups, upload photos and videos into the top folder of the library, and
delete them (🗑 in the viewer: into MEGA's rubbish bin, then removed on the PC
and from MediaVault at its next scan).

1. Install the MEGA desktop app and sync the existing library folder with a
   MEGA folder. Do not move the files: local configs store absolute paths, so
   moved files would lose their ratings.
2. On the iPhone, open <https://next876.github.io/Mediavault/mobile/> in
   Safari, tap Share, then Add to Home Screen, and start it from there.
3. Sign in with the MEGA account and pick a folder from the list.

- Any folder in the MEGA Cloud Drive can be opened, also one without a
  MediaVault config; only folders synced with a config reach MediaVault.
- Uploads appear on the PC once the MEGA app has synced, the next time
  MediaVault starts (AI-mode configs only sync on request).
- The password is never stored on the phone, only the session. "Abmelden"
  removes the session and all cached files. Ratings and views that could not
  be sent yet are lost with it; the phone asks again before deleting them.
- The stored session gives full access to the MEGA account: treat the phone
  like a logged-in MEGA app. "Abmelden" ends it.
- MediaVault writes the library's scores, groups, wheel lists and theme to
  `_MediaVault/phone.json` in the library folder (no leading dot, so the MEGA
  app syncs it). The phone never changes that file; every rating or viewing
  on the phone becomes a new small file in `_MediaVault/changes/`, which
  MediaVault applies the next time it starts (or switches to the config) and
  then deletes. Ratings from phone and PC therefore never overwrite each other.
- Only files MediaVault already knows show a score on the phone; a photo
  uploaded from the phone can be rated after the next MediaVault start.
- Back in front after two minutes or more, the phone app starts over to pick up
  new files and the latest `phone.json` (not while uploading, showing an item or
  signing in) and returns to the same page, search, filter and scroll position.
- Pulling down at the top of a page, or "Aktualisieren" under "Mehr", does the
  same at once.
- MediaVault also puts the previews of the library's videos into
  `_MediaVault/thumbs/`, so the phone shows them without downloading the
  videos. A video MediaVault does not know yet shows ▶ until it was opened
  once or MediaVault started again.
- Items with a score of 20 or less are sorted out, as on the PC: the grid hides
  them and no random pick draws them. Choose "Aussortiert" in the group
  filter to see them; from a score of 21 on they are back in their group.
- "Ansicht" draws from the grid as shown last, with its group filter and search;
  "Alles" from all images and videos. The 🎲 in the header is the smart pick from
  the grid. Smart and groups need the data from the PC.
- A rating can be taken back for six seconds ("Rückgängig").
- GIFs count as videos, on the PC and on the phone.
- "Löschen" in MediaVault asks whether to delete the files too: they go to the
  system trash (in a MEGA folder also to MEGA's rubbish bin, so they vanish
  on the phone), or only the entries are removed. An entry whose file cannot
  be deleted stays.
- An upload can be cancelled; what failed can be sent again with one tap. iOS
  stops uploads in the background, so keep the app open.
- The phone skips uploads whose content is already in the library (same size
  and MEGA checksum, any name or date) and lists them after the upload. Only
  byte-identical files match; files uploaded before December 2026 carry no
  checksum and are not recognized.
- The folder scan of normal configs deletes files that are byte-identical
  copies of a file MediaVault already has (e.g. the same picture uploaded
  twice). The file with the entry and its ratings stays; in a MEGA folder the
  deleted copy can be restored from MEGA's rubbish bin.
- Deleting a file (also on the MEGA website, which removes it locally) removes
  its entry at the next scan: at start, on a config switch or with
  "Ordner synchronisieren"; AI configs too, at start and on a config switch.
  Nothing is removed while the folder is
  unreachable or when every file of it is missing. MEGA's local `Rubbish`
  folder is never scanned.
