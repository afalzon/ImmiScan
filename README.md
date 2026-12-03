# ImmiScan

**Scanned photos, sorted and imported.**

Turn flatbed scans into an organised Immich library. ImmiScan combines
multi-photo cropping, straightening, metadata review and import in one
container with a keyboard-friendly web interface.

ImmiScan is an independent project, not affiliated with Immich.
Early-stage software: test with copies before enabling unattended processing.

> **Before scanning:** ImmiScan removes successfully copied files from the
> scanner inbox to free their filenames. It keeps a verified original in its
> data folder. Local data cleanup defaults to **imported originals and crops
> after 15 days**. Check [Data cleanup](#data-cleanup) and your backups before
> relying on the local files as an archive.

## Contents

- [Quick start](#quick-start)
- [NAS paths and remote access](#nas-paths-and-remote-access)
- [First scan: a recommended workflow](#first-scan-a-recommended-workflow)
- [Processing modes](#processing-modes)
- [Step 1: find and crop photos](#step-1-find-and-crop-photos)
- [Step 2: review, straighten and import](#step-2-review-straighten-and-import)
- [Step 3: imported history](#step-3-imported-history)
- [Settings reference](#settings-reference)
- [Profiles and user accounts](#profiles-and-user-accounts)
- [Immich integration](#immich-integration)
- [Files, backups and limits](#files-backups-and-limits)
- [Troubleshooting](#troubleshooting)
- [Updating ImmiScan](#updating-immiscan)
- [Development](#development)

Screenshots below use illustrated demo scans and example accounts, not personal
photos. They show the narrow-window layout; wider windows place the scan list
beside the viewer. The isolated demo uses `/fixture` paths; normal deployments
use `/input` and `/data` as described below. Counts and version labels may differ.

## Quick start

Requires Docker with Compose. The image is built locally from source; there
is no prebuilt image release yet. Python 3.12 and ExifTool are included.
Native dependencies have AMD64/ARM64 wheels, but test your NAS architecture.

```sh
git clone https://github.com/afalzon/ImmiScan.git
cd ImmiScan
cp .env.example .env
mkdir -p input data
```

Edit `.env` before starting:

```dotenv
IMMISCAN_PASSWORD=choose-a-long-random-password
IMMISCAN_SECURE_COOKIE=0
PUID=1000
PGID=1000
TZ=UTC
BIND_ADDRESS=127.0.0.1
PORT=8088
SCAN_PATH=./input
DATA_PATH=./data
```

| Variable | What to configure |
| --- | --- |
| `IMMISCAN_PASSWORD` | A strong password for the ImmiScan `admin` login, separate from Immich. Do not leave the example placeholder. |
| `IMMISCAN_SECURE_COOKIE` | Set to `1` only when accessing ImmiScan exclusively over HTTPS. |
| `PUID`, `PGID` | The container user's numeric IDs. Run `id` on the host to inspect your account. The user needs to read scans, write/delete in the scanner inbox, and write to the data folder. |
| `TZ` | Container timezone, for example `UTC` or `Australia/Sydney`. See [Capture dates](#capture-dates) for how photo dates are written. |
| `BIND_ADDRESS` | `127.0.0.1` restricts access to the Docker host. For trusted LAN access, use the host's LAN IP. |
| `PORT` | Host web-interface port; default `8088`. |
| `SCAN_PATH` | Existing host scanner inbox, mounted as `/input`. |
| `DATA_PATH` | Dedicated host data folder, mounted as `/data`. Stores originals, crops, settings and history. |

Pre-create the host folders with the correct permissions. Do not run another
automatic photo processor against the same inbox unless you intentionally
want competing processors and both outputs.

```sh
docker compose up -d --build
docker compose logs -f
```

Open `http://localhost:8088` on the Docker host. Sign in as **admin**, using
`IMMISCAN_PASSWORD`. The installed version appears beneath the logo on both
the sign-in and main pages.

## NAS paths and remote access

### Host paths versus container paths

Set host NAS paths in `.env`, for example:

```dotenv
SCAN_PATH=/volume1/imagescan
DATA_PATH=/volume1/docker/immiscan/data
```

In the web interface, use **container paths**, not the host paths:

| Host location in this example | Path inside ImmiScan |
| --- | --- |
| `/volume1/imagescan` | `/input` |
| `/volume1/imagescan/family` | `/input/family` |
| `/volume1/docker/immiscan/data` | `/data` |

Choose a dedicated ImmiScan data directory. Existing photo-processor/review
directories are not migrated automatically. The scanner should write to
`SCAN_PATH` or to the subfolder assigned to its intended profile.

The watcher reads only files directly inside the configured inbox, not
recursive subfolders. A scan must have an unchanged file signature across
polls and be at least five seconds old. Prefer scanner software that writes
with a temporary **non-image extension**, then atomically renames the finished
file. A transfer that pauses for more than five seconds can otherwise appear
complete.

### Access from another device

- For trusted LAN access, set `BIND_ADDRESS` to your NAS's LAN IP, recreate
  the container, then open `http://YOUR_NAS_IP:8088`.
- Change `PORT` if another application already uses it.
- An SSH tunnel keeps the default localhost binding:
  `ssh -L 8088:127.0.0.1:8088 your-user@your-nas`.
- For regular remote use, put ImmiScan behind an HTTPS reverse proxy.
  Preserve the **Host** and **Origin** headers, set
  `IMMISCAN_SECURE_COOKIE=1`, and recreate the container.

Plain HTTP does not encrypt passwords or sessions. Never expose it directly
to the internet or an untrusted network.

## First scan: a recommended workflow

1. Sign in and select the correct profile, if you have more than one.
2. Leave **Mode** set to **Manual** while learning your scanner's output.
3. Open the **Settings** gear. Configure backing colour and crop defaults;
   review the cleanup policy. Save settings.
4. Use **Upload scan**, or scan into the configured inbox.
5. In **Step 1**, select the scan and click **Detect photos**. Inspect every
   numbered region and its right-hand crop preview. Correct the regions or
   draw them manually if detection is wrong.
6. Click **Create cropped photos**.
7. In **Step 2**, inspect each photo. Straighten it, apply the rotation, then
   enter whatever date, tags and description you know.
8. Use **Save & next** to review the queue without importing yet.
9. Configure your Immich URL/API key in **Settings**, save, and use
   **Test saved connection**.
10. Import an individual photo with **Save & import**, or use **Import queue**
    once every photo's review details have been saved.
11. In Immich, verify the results, assign faces and remove the temporary
    `new` tag after reviewing.

Once detection is reliable, **Semi automatic** usually offers a convenient
balance: ImmiScan makes crops automatically, but you still review before upload.

## Processing modes

Use the header **Mode** dropdown or the mode field in **Settings**.

| Mode | New scans | Import behaviour |
| --- | --- | --- |
| **Manual** (default) | Collected into Step 1; you detect/draw and create crops. | Import only when you request it. |
| **Semi automatic** | Detected, cropped and straightened automatically. | Waits in Step 2 for review and manual import. |
| **Fully automatic** | Detected, cropped and straightened automatically. | Applies defaults and imports without review. Requires an Immich URL and API key. |

- Semi-automatic mode opens **Step 2** when you load or refresh the page.
- Switching to an automatic mode processes existing waiting scans too.
  Fully automatic mode can also import waiting photos.
- To take manual control, select **Manual**. Current work finishes first;
  the watcher can still collect new scans.
- Failed items wait for your intervention rather than retrying indefinitely.
- Modes and settings belong to each profile. Other profiles' workers can
  continue processing while you work in the selected one.

## Step 1: find and crop photos

![Step 1 with two detected regions and a selected crop preview](Images/screenshots/step-1-crops.png)

### Add a scan

Use **Upload scan** to select one or more image files from your device, or
let the watcher collect scans from the inbox. Browser uploads do not require
a file to remain in the scanner folder.

After a watched scan is copied, validated, recorded and checked against its
saved original, ImmiScan removes the inbox file to free its filename. If the
file changes during cleanup, it is kept under a `recovered-...` filename
instead of being deleted. Permission or copy errors appear in the UI/logs.

### Detect or draw crop regions

1. Select a scan in the left list.
2. Click **Detect photos** to estimate rectangular outlines.
3. Select each numbered region to inspect it in the **Crop preview** panel.
4. Adjust that region's fields, or clear the estimates and drag rectangles
   directly on the scan.
5. Click **Create cropped photos** when all intended regions are correct.

For a scan containing **two photos**, create two regions: one around each
photo. Each region becomes a separate Step 2 image. Do not use whole-image
cropping unless you want the entire scan, including its backing, as one image.

| Control | Use |
| --- | --- |
| **Detect photos** | Replace the current regions with estimated outlines using saved detection settings. |
| **Use whole image** | Make one crop covering the scan. Useful when you deliberately want a single full-scan image. |
| **Clear crops** | Remove the proposed regions, then draw new ones. Does not delete saved photos. |
| **Centre X / Y (%)** | Position the selected crop relative to the scan dimensions. |
| **Width / Height (%)** | Set the selected crop's dimensions relative to the scan. |
| **Deskew (degrees)** | Align the crop region with a tilted photo. Inspect the resulting preview. |
| **Margin (%)** | Start with the default; positive values expand the crop and negative values trim its edges. Allowed range: `-30` to `20`. |
| **Remove selected crop** | Remove just that proposed region before processing. |
| **Measure near-white pixels** | Measure each proposed crop against the blank-filter threshold, without creating photos. |
| **Create cropped photos** | Save a separate cropped/straightened photo for each retained region. |

The highlighted numbered region is the one you are editing. A dashed outline
shows the final crop when a margin is applied; the right preview includes
margin and deskew. Coloured backing works best. Without it, ImmiScan tries
rectangular edge detection. Touching, overlapping or low-contrast photos may
need manually drawn regions.

Detection is an estimate, not a guarantee. No outlines produces an error,
not a silent whole-scan upload.

### Refresh or hide scans

- **Refresh Step 1** checks the inbox for finished scans immediately. Wait
  for transfers and queued work first. Successfully copied files are removed
  from the scanner folder; existing saved scans and browser uploads remain.
- **Ignore scan** hides that entry without deleting its saved original or
  photos. Refresh is not a general undo for ignoring a scan: an ignored scan
  can be restored by refresh only if its matching source is still present.

## Step 2: review, straighten and import

![Step 2 with an alignment grid, rotation preview and metadata fields](Images/screenshots/step-2-review.png)

### Straighten a photo

1. Select the cropped photo.
2. Enable **Show alignment grid** for fixed horizontal/vertical guides.
3. Use the `-90`, `-45`, `-1`, `+1`, `+45` or `+90` degree buttons, or type an
   angle in **Rotation preview (degrees)**. Typed values can use `0.1` degree
   increments; positive angles rotate clockwise.
4. Click **Apply rotation** to change the saved photo, or **Reset preview**
   to abandon the preview.

The grid does not rotate with the photo and is never saved into it. Preview
edges can be clipped. Apply or reset a pending rotation before saving,
cropping or importing.

### Enter review details

| Field/action | Behaviour |
| --- | --- |
| **When was it taken?** | Blank, `YYYY`, `YYYY-MM` or `YYYY-MM-DD`. Do not invent a date just to fill the field. |
| **Date is approximate** | Mark a known full date as uncertain. Partial dates are approximate automatically. |
| **Tags** | Comma-separated labels, for example `family, beach, holidays`. |
| **Description** | A single line about people, place, occasion or memories; up to 2,000 characters. |
| **Save & next** | Save this photo's review details and advance, without importing it. |
| **Save & import** | Save this photo's details and queue its import. |
| **Next** | Advance without saving current edits. |
| **Import queue** | Queue imports using already-saved details. Does not include unsaved edits. |

**Keyboard workflow:** Tab between fields; Enter submits the review form to
save and advance. Apply/reset rotation first. This is useful when reviewing
a large batch: enter what you know, save, then import the reviewed queue.

Defaults are copied into newly created crops. Changing defaults later does
not rewrite existing photos.

### Descriptions for a batch

There are three levels:

1. **Default description for new crops** in Settings supplies future crops.
2. **Description** in Step 2 edits the selected photo.
3. **Apply description to Step 2 queue** replaces descriptions on **all
   editable photos in the current profile's Step 2 queue**. It is not limited
   to one source scan. A blank description clears them.

The queue-wide action preserves imported, importing and partially uploaded
photos. Unsaved changes in other fields are not included. Review the queue
before using it when more than one batch is present.

### Trim, remove or re-crop

| Action | What changes | Important limit |
| --- | --- | --- |
| **Crop photo** | Draw a rectangle on the current cropped photo, then **Apply crop** or **Cancel**. Review details remain. | Applying replaces that crop; trimmed edges cannot be recovered here. |
| **Remove photo** | Permanently delete an unimported crop and its temporary upload copy. | Keeps the original and sibling crops; cannot remove uploaded/partially uploaded photos. Useful for unwanted blank crops. |
| **Return to Step 1** | Remove this photo from the review queue and make its original available for re-cropping. Old crop/details remain on disk until eligible cleanup. | The old review details do not transfer to new crops. |
| **Reset current photos** | Return all eligible unimported photos to their original scans for re-cropping. | Keeps imported/partially uploaded photos; reports unavailable originals. Wait for queued work first. |

**Before re-cropping a multi-photo scan, switch to Manual.** Other photos from
the scan stay in their current steps. Draw only the region you need to replace.
In semi-automatic mode, returned scans are detected **as a whole again** and
can duplicate sibling photos, including already-imported ones.

In manual and fully automatic modes, returned scans wait for manual
re-cropping. A scan whose original has expired cannot be returned for re-crop.

## Step 3: imported history

The **Imported** tab shows completed imports and their saved review details.
A photo counts as imported only after Immich returns its asset ID and confirms
tag assignment.

If local cleanup has removed a crop, its history remains but the local preview
does not. View the photo in Immich. Corrections to uploaded dates, tags,
descriptions and faces should be made there.

After reviewing in Immich, remove the temporary **new** tag. The permanent
**scanned** tag identifies the scan source.

## Settings reference

Open the header **Settings** gear. Settings apply to the selected profile.
Click **Save settings** before testing a connection or using new detection
settings. Host mounts must be changed in Compose, not in this form.

<details>
<summary>View the Settings screenshot</summary>

![Settings for detection, defaults, folders and local retention](Images/screenshots/settings.png)

</details>

### Processing and connection

| Setting | Purpose |
| --- | --- |
| **Processing mode** | Manual, semi automatic or fully automatic; see [Processing modes](#processing-modes). |
| **Server display name** | A label for the destination server; it does not change the URL or account. |
| **Immich server URL** | Your reachable HTTP(S) Immich base URL, for example `https://photos.example.com`. |
| **API key** | A key owned by the destination Immich account with the permissions below. Leave blank to keep the saved key. |
| **Remove saved API key** | Explicitly clear the stored key. The browser never receives its saved value. |
| **Test saved connection** | Test the saved Immich connection. Scanning/cropping do not require a key. |

A successful connection test does not replace checking the upload and tagging
permissions; verify a first individual import before importing a batch.

### Crop detection

| Setting | Default / range | When to change it |
| --- | --- | --- |
| **Use a coloured backing sheet** | On | Turn off for edge detection when no coloured sheet is present. |
| **Backing colour** | Magenta (`#ff00ff`) | Match the actual backing colour in the scanned image, not just the physical sheet. |
| **Colour tolerance** | `55`; `1`-`200` | Allow variation in the backing colour. Test detection after adjusting; too much tolerance may include photo colours. |
| **Margin (%)** | `0.8`; `-30` to `20` | Expand or trim new crop boundaries. Override separately for each Step 1 region. |
| **Minimum photo area (% of scan)** | `4`; `0.5`-`90` | Lower if small photos are missed; raise if small fragments are being detected. |
| **Skip near-white crops** | Off | Filter mostly white regions that are not real photos. |
| **Minimum near-white pixels (%)** | `98`; `1`-`100` | A crop at or above this percentage is skipped when the filter is enabled. |

**Near-white** means all three RGB channels are at least `245`. It does not
measure magenta backing, identify faces or guarantee that an image is blank.
Light photos can be skipped.

Use **Measure near-white pixels** before enabling filtering. Step 1 measures
proposed crops before JPEG encoding; Step 2 measures the saved JPEG, so
compression and later edits can change the result. The filter affects only
new crops, including manually drawn ones. If all regions are filtered, the
scan waits with an error and its original is kept subject to retention.

### Defaults and folders

| Setting | Purpose |
| --- | --- |
| **Default tags/date/description** | Initial metadata for newly created crops. Especially important in fully automatic mode. |
| **Watch the inbox for new scans** | Collect new scanner-folder files automatically. Turning it off does not stop processing already-queued items. |
| **Inbox directory** | Existing folder inside `/input`; profile accounts are restricted to their assigned input root or subfolders. |
| **Originals directory** | Location for new saved scans inside the profile's data root. |
| **Cropped directory** | Location for new generated JPEGs inside the profile's data root. |

Inbox, originals and cropped directories must not overlap. Changing output
folders affects future files; it does not move existing ones. For users/open
profiles, use folders inside that profile's data directory, not another
profile's folder.

### Data cleanup

| Remove local files | What becomes eligible |
| --- | --- |
| **Never** | Disable automatic local image deletion. |
| **Imported originals only** | Originals after all active photos from the scan have been imported and retained for the configured days. Keep cropped previews. |
| **Imported originals and crops** (default) | Completed crops plus eligible shared originals. |
| **All originals and crops, including unimported** | Also expire unimported/failed work using its creation age. This can permanently delete work you have not uploaded. |

**Keep for (days)** defaults to **15**; allowed range is `1`-`36500`.
For imported photos, the countdown starts at successful import, not the
historical capture date. Original scans must also have reached the configured
age and wait until their active photos qualify. Recent sibling crops keep a
shared original from expiring.

Existing imported photos without a recorded import time start their countdown
on upgrade. With the all-files option, unimported work is timed from creation.
That option requires confirmation when saving.

Cleanup runs at startup and approximately hourly, and is skipped while work
is queued. It removes tracked local image files and associated upload copies,
not settings, the database, history or Immich assets. It is not a general purge
of arbitrary files placed under `/data`.

Deleted originals cannot be re-cropped; deleted crops cannot be previewed or
uploaded locally. Use **Never** if you intend to keep ImmiScan as a local
archive, and back up the data regardless of the selected policy.

## Profiles and user accounts

![Admin profile management with an open profile and a password-protected user](Images/screenshots/profiles.png)

### Choose an account type

| Type | Who can use it | How to open it |
| --- | --- | --- |
| **Admin** | Administrator | Sign in as `admin` with `IMMISCAN_PASSWORD`. Keeps existing scans/settings after upgrade. |
| **Open profile** | Admin only | Sign in as admin, then select it from the header **Profile** dropdown. |
| **User with password** | User with their own credentials | Sign out and sign in with that username/password. Admin cannot select it in the dropdown. |

Each profile has its own input folder, settings, queue, outputs and Immich
API key. All profiles' workers run independently, even when they are not
currently selected.

### Create a profile

1. Create its input subfolder on the NAS first, for example
   `/volume1/imagescan/family`. Grant the container read/write/delete access.
2. Sign in as **admin**, then click **Profiles** in the header.
3. Enter a unique name and select the profile type.
4. Enter the **container path**, for example `/input/family`.
5. For a user, enter a username and a temporary password.
6. Click **Create profile**.
7. Configure the new profile's settings and destination Immich key:
   select an open profile as admin, or sign in as the protected user.

Profile input roots must be existing, non-overlapping subfolders of `/input`.
The assigned root stays with the profile; its inbox can point to that root
or a subfolder. The admin can keep `/input` as its direct-file inbox without
watching the other profiles' subfolders.

Usernames are 3-32 characters: letters, numbers, dots, underscores or hyphens,
starting with a letter/number. `admin` is reserved. User passwords must be
10-256 characters.

### Temporary passwords and resets

- A new user signs in with the admin-chosen temporary password, then must
  choose a different password before using the application.
- To reset a user, open **Profiles** as admin, enter a new temporary password
  beside that user and click **Reset password**. Existing sessions become
  invalid; the next sign-in requires another password change.
- Users can change their password using the header **Password** button.
- Change the admin password in `.env` (`IMMISCAN_PASSWORD`) and recreate the
  container; it is not changed through the user-password form.

Switching profiles discards unsaved edits. Other tabs must reload before
operating on the newly selected profile. A protected user sees only their own
settings, not the admin's profile-management controls.

Passwords are salted hashes; sessions expire after 12 hours. Use **Sign out**
when finished. Sign-in attempts are limited per connecting IP; clients behind
a reverse proxy may share that limit.

These accounts are **not private from a trusted administrator**: an admin can
reset a password and sign in as the user, and the NAS administrator can access
the underlying files.

## Immich integration

Supports the Immich 2.x/3.x upload and tagging API shapes. Create an API key
in the **destination account** with:

```text
server.about
asset.upload
tag.create
tag.asset
```

Enable **Account Settings → Features → Tags** in Immich. ImmiScan does not
need an administrator key or permissions to delete assets, pause jobs or
manage albums.

Each import gets:

- **scanned**: permanent source tag.
- **new**: temporary review marker; remove it in Immich after checking.
- The photo's saved tags, initially populated from defaults.
- **date-approximate** if the date is partial or marked approximate.

Permanent tags, capture dates and descriptions are embedded in a separate
upload copy using ExifTool. Immich extracts descriptions during its metadata
job. The `new` marker is not embedded, so extraction does not reintroduce it.

### Capture dates

| Input | Uploaded date | Approximate? |
| --- | --- | --- |
| Blank | No date inferred by ImmiScan; Immich may show the upload date. | No |
| `1994` | 1 January 1994 | Yes |
| `1994-07` | 1 July 1994 | Yes |
| `1994-07-23` | 23 July 1994 | Only if you check the approximate box |

Known dates are written at noon UTC with an explicit timezone. Check historic
dates in your Immich display timezone. The original input precision remains
in ImmiScan's database. Dates are not inferred from filenames or scanner
timestamps. Automatic mode uses a capture date only if you set the default.

### Failures and duplicates

If tags fail after upload, the asset ID is saved. Use **Retry import / tags**
to finish tagging without uploading again; partially uploaded items are
locked against local edits/removal.

A connection loss before an asset ID is returned can require a retry.
Immich's checksum duplicate detection provides additional protection, but
verify the library. If Immich identifies an existing duplicate, ImmiScan
applies requested tags to that asset without overwriting its existing date,
description or metadata. Make corrections to the existing asset in Immich.

## Files, backups and limits

| Location | Contents |
| --- | --- |
| `/input` | Read-write scanner inbox. Successfully saved source files are removed to free filenames. |
| `/data/originals` | Admin's saved original scans, unless configured elsewhere. |
| `/data/cropped` | Admin's generated JPEGs, unless configured elsewhere. |
| `/data/immiscan.sqlite3` | Admin settings, queue and review/import history. |
| `/data/profiles/<id>/` | Each additional profile's independent database and image files. |
| `/data/profiles.sqlite3` | Profile/account registry and session records. |
| `/data/.session-key` | Persisted session-signing key. |

Back up **all of `/data`**, including hidden files, plus your Immich database
and library. The scan inbox is not an archive. Stop ImmiScan for a consistent
file/database backup and restore the data directory as a unit.

Keep databases private: Immich API keys are plaintext in saved settings,
protected by filesystem permissions rather than encryption. The web API never
returns a saved key. Do not publish database backups or `.env`.

Limits:

- JPEG, PNG, single-page TIFF and BMP inputs; RGB JPEG outputs.
- Up to 100 MiB per browser upload and 60 million pixels per scan.
- Multi-page TIFFs must be split first.
- ICC profiles and scanner metadata are not preserved in cropped JPEGs;
  saved original scans retain the source bytes until cleanup.
- Only one ImmiScan process/container may use a data directory.
- Each worker is serial. Interrupted processing/imports are marked for retry
  after restart.

## Troubleshooting

| Symptom | Check/action |
| --- | --- |
| Cannot open the UI from another device | Check `BIND_ADDRESS`, `PORT`, NAS firewall and container logs. `127.0.0.1` allows only the host or a tunnel. |
| Profiles button is missing | Sign in as admin. Verify the deployed source includes profiles and rebuild the container. Users do not see admin controls. |
| New scans do not appear | Check the selected profile, container inbox path and watcher checkbox. The watcher is not recursive. Wait for file transfer completion; use Refresh Step 1. |
| Scanner keeps adding numbers or runs out of filenames | Check write/delete permissions and that `/input` is not still mounted `:ro` in an old Compose configuration. Recreate the container after mount changes. |
| No outlines, wrong outlines or a whole backing region | Match backing colour to the scan; adjust tolerance/minimum area, or draw regions manually in Manual mode. |
| Crops include unwanted borders | Use a negative margin or trim with Crop photo. Check the selected region's preview. |
| A light photo disappears | Disable Skip near-white crops or adjust its threshold after measuring. It is a brightness filter, not a guaranteed blank detector. |
| Save/import/crop controls are disabled | Apply/reset pending rotation; check mode and whether the item is importing or already has an Immich asset ID. |
| Returning photos creates duplicates | Switch to Manual before returning; draw only the regions needing replacement. Semi automatic re-detects the whole scan. |
| Immich rejects upload/tagging | Test the saved connection, check URL, API permissions and Tags feature. Read the visible error; retry failed tags rather than editing a partial upload. |
| Description/date differs in Immich | Wait for metadata extraction; check timezone and whether the asset was an existing duplicate. Edit existing duplicates in Immich. |
| Preview or original is unavailable | Check retention settings and backups. Imported history remains after local files expire. |
| Active profile changed / session expired | Reload and sign in if needed. Another tab may have switched profile, or a password reset invalidated the session. |
| Login fails immediately over HTTP | Secure cookies require HTTPS. Check `IMMISCAN_SECURE_COOKIE` and your reverse proxy. |

Inspect logs with:

```sh
docker compose logs --tail=100 immiscan
```

Errors are shown in the interface and container logs. Avoid repeatedly
re-uploading a failed item without checking whether Immich already received it.

## Updating ImmiScan

Back up `/data` first. For a clean checkout tracking the desired branch:

```sh
git pull --ff-only
docker compose up -d --build
docker compose logs --tail=100 immiscan
```

Do not overwrite local source changes to force an update. Rebuilding matters:
pulling source alone does not change a running container.

Refresh the browser and check the version beneath the logo. Existing admin
scans/settings remain in the admin profile. Review new defaults, especially
local retention. When upgrading from a read-only scanner mount, update Compose
and folder permissions so successfully copied source files can be cleared.

## Development

```sh
docker build -t immiscan:test .
docker run --rm -v "$PWD/tests:/app/tests:ro" immiscan:test \
  python -m unittest discover -s tests -v
```

Tests generate synthetic scans and use a local mock Immich server; no private
images or real credentials are required. The same test command runs in CI.
The screenshots in this guide are captures of the real web UI using
illustrated test images.

## Licence

[MIT](LICENSE). Runtime dependencies retain their respective licences.
