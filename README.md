# ImmiScan

**Scanned photos, sorted and imported.**

Turn flatbed scans into an organised Immich library. ImmiScan combines
multi-photo cropping, straightening, review, tagging and import in one
container with a keyboard-friendly web interface.

Early-stage software: test with copies before enabling unattended imports.
ImmiScan is an independent project, not affiliated with Immich.

## One workflow, three modes

| Mode | Behaviour |
| --- | --- |
| Manual (default) | Scans wait for you to detect or draw crops, adjust margins and deskew, then create photos. Review dates/tags before importing. |
| Semi automatic | New scans are cropped/straightened automatically. Review the resulting photos and click Import when ready. |
| Fully automatic | Detect photos, crop/straighten, apply default tags/date and upload to Immich without review. Errors stop that item for manual attention. |

Switch modes using the header dropdown or in **Settings**. Fully automatic mode also processes existing
waiting scans and photos. It does not retry failed items indefinitely.
In semi-automatic mode, the web interface opens Step 2 on page load.
Switch to **Manual** to stop automatic processing after current work finishes
and handle scans yourself. The inbox can still be watched and new scans
collected. Switching back to an automatic mode processes waiting items; fully
automatic mode can also import waiting photos.

### Tabs

- **Scanned / uploaded** — watched-folder scans and browser uploads, with a
  multi-region crop editor. Drag a rectangle for each photo, or detect
  outlines. Adjust the centre, dimensions, deskew angle and margin for each
  photo. Margins start at the configured default; negative margins trim and
  positive margins expand the crop. When a margin is applied, the dashed
  outline shows the final crop.
  Select a numbered photo to see its crop, margin and deskew in the preview
  beside the scan.
  **Ignore scan** hides a selected entry without deleting its original or
  photos. **Refresh Step 1** checks the watched folder for completed scans.
  Existing queued scans and browser uploads are kept, even after their source
  files have been removed from the scanner folder. Wait for queued work and
  file transfers to finish first.
- **Cropped & rotated** — review the results, preview and apply rotations
  using 90°, 45°, or 1° buttons or enter an angle in 0.1° increments, enter dates,
  tags and a description, save with Enter, or import. Enable **Show alignment grid**
  beside the rotation controls for fixed guides while straightening. The grid
  is preview-only and is never saved into the photo. Set a default description
  in Settings for new crops, or use **Apply description to Step 2 queue** to
  replace descriptions on all editable photos in the queue. Imported, importing
  and partially uploaded photos are not changed. Use **Crop photo** to trim the current
  photo in place; its review details stay intact, but trimmed edges cannot be
  recovered there. **Remove photo** permanently deletes an unimported cropped
  image and its temporary upload file, while keeping the original scan and
  other photos. Imported or partially uploaded photos cannot be removed here.
  Use **Return to Step 1** to remove a
  selected unimported photo from this queue and re-crop its original scan.
  Other photos from that scan remain unchanged. The returned crop and its
  saved details are retained on disk, but its details are not transferred to
  new crops. In semi-automatic mode the whole returned scan is automatically
  detected again, potentially duplicating other photos, including imported
  ones; a warning appears before returning it. Switch to Manual
  first if you want to draw only the regions to replace. In manual and fully
  automatic modes returned scans wait for manual re-cropping. Uploaded or
  partially uploaded photos cannot be returned. The queue survives restarts.
  **Reset current photos** returns all eligible unimported photos to their
  original scans for re-cropping, retaining their old files and details
  on disk. Imported and partially uploaded photos remain unchanged; avoid
  drawing them again when re-cropping shared scans. Photos whose originals
  are unavailable are skipped and reported. Wait for queued work to finish
  before resetting.
- **Imported** — local history, retained cropped photos and review details.
- **Settings** (gear in the header) — processing mode, backing colour/tolerance, per-photo
  margin, minimum area, directories, defaults and Immich connection.

The optional **Skip near-white crops** filter is off by default. When enabled,
it skips any new crop (including manually drawn crops) if the configured
percentage of its pixels has red, green and blue values of at least 245.
Light photos can be skipped, so test the threshold before using automatic
mode. If every crop is skipped, the scan is marked with an error for review;
the original is retained. The filter does not affect existing crops.
Use **Measure near-white pixels** in Step 1 to compare each proposed crop
with the current threshold before processing, even when the filter is off.
In Step 2 the measurement uses the saved JPEG, so compression or subsequent
edits can make its percentage differ from the original filter measurement.

Multiple separate photos per scan are supported. Coloured backing sheets
work best; without a sheet, ImmiScan tries rectangular edge detection.
Touching, overlapping or low-contrast photos may need manually drawn crops.
Automatic outlines are estimates, not guaranteed correct crops. No outlines
means a visible error, never a silent whole-scan upload.

## Quick start (Docker Compose)

Requires Docker with Compose. Images are built locally from source; there
is no prebuilt image release yet. Python 3.12 and ExifTool are included in
the container. Native dependencies have AMD64/ARM64 wheels, but test your
NAS architecture before deployment.

```sh
git clone https://github.com/afalzon/ImmiScan.git
cd ImmiScan
cp .env.example .env
mkdir -p input data
```

Edit `.env`:

```dotenv
IMMISCAN_PASSWORD=choose-a-long-random-password
PUID=1000
PGID=1000
TZ=UTC
BIND_ADDRESS=127.0.0.1
PORT=8088
SCAN_PATH=./input
DATA_PATH=./data
```

Set `PUID`/`PGID` to an account with **read** access to the scanner folder
and **write** access to the data folder. Pre-create those host folders with
the correct permissions. Do not run both ImmiScan and another automatic
processor against the same inbox unless you intentionally want both outputs.

```sh
docker compose up -d --build
docker compose logs -f
```

Open `http://localhost:8088` on the Docker host and sign in. The administrator
username is **admin** and its password is `IMMISCAN_PASSWORD` from `.env`.
This is separate from Immich. Existing scans and settings remain in the admin
profile after upgrading.
The installed version appears beneath the logo on both the sign-in and main
pages. Rebuild and recreate the container to deploy a newer version.

### Profiles and user accounts

Sign in as **admin**, then click **Profiles** in the header to create profiles
and manage users. Use the **Profile** dropdown to select an open profile;
the **Settings** gear edits that selected profile's settings and Immich API key.
Protected users see only their own settings, not the admin's profile controls.

The admin can create **open profiles**, which only the admin can select, and
**users**, who sign in with their own username and password. Each has a
separate queue, output files, settings and Immich API key. The admin chooses a
temporary password when creating or resetting a user; that user must change it
at sign-in. A reset signs out existing user sessions. The admin cannot switch
into password-protected accounts, but can reset a password and sign in as that
user, and the NAS administrator can access the underlying files; these accounts
are not private from a trusted administrator.

Create a separate, existing subfolder under `SCAN_PATH` for each profile before
adding it. The container needs write/delete permission on that folder to clear
successfully copied scans. Profile input folders cannot overlap.
Use the container path (for example `/input/family`) when creating a profile.
The assigned input root stays with that profile; its inbox setting may point
to that folder or a subfolder.
Each profile processes its own waiting scans independently, including while
another profile is selected. Changing profiles discards unsaved edits; other
open tabs must be reloaded before they can operate on the new profile.

Passwords are stored as salted hashes. Sessions expire after 12 hours. Sign-in
attempts are limited per connecting IP address; a reverse proxy may make users
share the same limit. Back up `profiles.sqlite3`, `.session-key`, and all of
`/data`; the profile databases also contain Immich API keys.

### NAS / remote access

- Set `SCAN_PATH` to your NAS scanner inbox and `DATA_PATH` to a **new**
  dedicated ImmiScan data directory. Existing photo-processor/review
  directories are not migrated automatically.
- To access `http://YOUR_NAS_IP:8088` over a trusted LAN, set `BIND_ADDRESS`
  to that NAS IP and recreate the container. Choose a different `PORT` if
  another app already uses 8088.
- The default binds localhost only. A safer remote option is
  `ssh -L 8088:127.0.0.1:8088 your-user@your-nas`, then browse localhost.
- For regular use, put it behind an HTTPS reverse proxy. Preserve the Host
  and Origin headers. When accessing only through HTTPS, set
  `IMMISCAN_SECURE_COOKIE=1` and recreate the container. Plain HTTP does not
  encrypt passwords or sessions; never expose it directly to the internet or
  an untrusted network.

Configure your Immich URL and API key in the web interface, then test the
connection. They are not required just to scan and crop. After upgrading
source, rebuild with `docker compose up -d --build`.

## Immich integration

Supports the Immich 2.x/3.x upload and tagging API shapes. Give an API key
from the destination account these permissions:

```text
server.about
asset.upload
tag.create
tag.asset
```

Enable **Account Settings → Features → Tags** in Immich. ImmiScan uploads
to the account that owns the key; it does not need an administrator key or
permission to delete assets, pause jobs, or manage albums.

Each import gets:

- `scanned` — a permanent source tag;
- `new` — a temporary review marker; remove it in Immich after checking
  dates/details and assigning faces;
- your default and per-photo tags;
- `date-approximate` when the date is partial or marked approximate.

Permanent tags, capture dates and descriptions are embedded in an upload copy
using ExifTool. Immich extracts the description during its metadata job.
If an upload matches an existing duplicate, its existing description is not
overwritten; edit it in Immich if needed. `new` is **not** embedded, so metadata extraction does not
reintroduce the review marker from the JPEG.

Enter a date as `YYYY`, `YYYY-MM` or `YYYY-MM-DD`, or leave it blank.
Missing month/day use January/1st; partial dates are marked approximate.
The original date precision is kept in ImmiScan's database. Known dates
are written at noon UTC with an explicit timezone; check historical dates
in your Immich display timezone. Unknown dates are not inferred from scan
filenames or the scanner clock; Immich may show the upload date. Automatic
mode uses the default date only if you explicitly set one.

An item is marked Imported only after Immich returns its asset ID and
confirms each tag assignment. If tags fail after upload, the asset ID is
saved: retrying finishes tags without uploading again. Uploaded items
cannot be edited locally; correct them in Immich. A connection loss before
an asset ID is returned can require a retry; Immich's checksum duplicate
detection provides additional protection, but verify your library. If Immich
identifies an existing duplicate, ImmiScan applies the requested tags to that
existing asset; it does not overwrite its existing date or metadata.

## Files, persistence and limits

- `/input` is a read-write mount for the scanner inbox. Only files directly
  inside the configured inbox are watched, not recursive subfolders.
  A file must have an unchanged size/mtime across polls and be at least
  five seconds old. Prefer scanner software that writes a temporary name
  without an image extension and atomically renames it when complete; a
  transfer that pauses longer than five seconds can otherwise appear complete.
- Once a scan is copied, validated and recorded in `/data/originals`, ImmiScan
  verifies the saved copy and removes the scanner-folder file to free its name.
  The container user needs write/delete permission on the scanner folder;
  errors are shown in the interface and logs. A changed file is kept as a
  `recovered-...` file rather than deleted. Recreate the container after
  changing the mount from read-only.
- In **Settings → Data cleanup**, choose never, imported originals only,
  imported originals and crops, or all originals and crops. The default is
  imported originals and crops after 15 days. Imported files are timed from
  successful import; existing imports without a recorded import time start
  their countdown when upgrading. An original shared by multiple photos is
  kept until all active photos qualify. The all-files option also permanently
  deletes unimported or failed work after the configured days from creation.
  Removed files cannot be previewed, imported or re-cropped; imported history
  remains. Cleanup runs at startup and roughly hourly, and is skipped while
  work is queued. It deletes local files only, not Immich assets.
- `/data/cropped` contains generated JPEGs. Review data, history, settings
  and the API key live in `/data/immiscan.sqlite3`.
- The web UI can choose an inbox **inside `/input`** and non-overlapping
  output folders **inside `/data`**. Host paths/mounts must be changed in
  Compose. Changing output folders affects new files, not existing ones.
- Back up **all of `/data`** and your Immich database
  and library. Keep the database private: its saved API key is plaintext,
  protected by filesystem permissions, not encrypted. API responses never
  return the saved key; a blank key field keeps it unless explicitly cleared.
- JPEG, PNG, single-page TIFF and BMP inputs; RGB JPEG outputs. Up to
  100 MiB per browser upload and 60 million pixels per scan. Multi-page
  TIFFs must be split first. ICC profiles and scanner metadata are not
  preserved in cropped JPEGs; the source scan is retained unchanged.
- Only one ImmiScan process/container may use a data directory. The worker
  is serial; interrupted operations are marked for retry after restart.

## Development

```sh
docker build -t immiscan:test .
docker run --rm -v "$PWD/tests:/app/tests:ro" immiscan:test \
  python -m unittest discover -s tests -v
```

Tests generate synthetic scans and use a local mock Immich server; no
private images or real API credentials are required. The same test command
runs in CI.

## Licence

[MIT](LICENSE). Runtime dependencies retain their respective licences.
