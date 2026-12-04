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
- [Automated configuration](#automated-configuration)
- [NAS paths and remote access](#nas-paths-and-remote-access)
- [Passwords, secrets and security](#passwords-secrets-and-security)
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

Requires Docker with current **Compose v2**. The prebuilt deployment targets
`ghcr.io/afalzon/immiscan`, with Linux AMD64 and ARM64 images containing
Python 3.12, ExifTool and the application dependencies.
Docker selects the matching architecture; 32-bit ARM NAS devices are not
included in these image targets.

**Publication status:** the publishing workflow is prepared, but the first
image has not been published yet. The pull commands below become usable after
publication. Until then, use the [local source build](#local-source-build).

After publication, you only need `compose.yaml` and `.env`; you do not need
Python, ExifTool or a source build installed on your NAS:

```sh
mkdir immiscan
cd immiscan
curl -fSL https://raw.githubusercontent.com/afalzon/ImmiScan/main/compose.yaml -o compose.yaml
curl -fSL https://raw.githubusercontent.com/afalzon/ImmiScan/main/.env.example -o .env
chmod 600 .env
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

The password in this example is a placeholder, not a safe password to reuse.
Generate a unique password in a password manager, and read
[Protecting the .env file](#protecting-the-env-file) before deploying.

| Variable | What to configure |
| --- | --- |
| `IMMISCAN_PASSWORD` | A strong password for the ImmiScan `admin` login, separate from Immich. Do not leave the example placeholder. |
| `IMMISCAN_SECURE_COOKIE` | Set to `1` only when accessing ImmiScan exclusively over HTTPS. |
| `PUID`, `PGID` | The container user's numeric IDs. Run `id` on the host to inspect your account. The user needs to read scans, write/delete in the scanner inbox, and write to the data folder. |
| `TZ` | Container timezone, for example `UTC` or `Australia/Sydney`. See [Capture dates](#capture-dates) for how photo dates are written, and the [tz database list](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones) for available time zones. |
| `BIND_ADDRESS` | `127.0.0.1` restricts access to the Docker host. For trusted LAN access, use the host's LAN IP. |
| `PORT` | Host web-interface port; default `8088`. |
| `SCAN_PATH` | Existing host scanner inbox, mounted as `/input`. |
| `DATA_PATH` | Dedicated host data folder, mounted as `/data`. Stores originals, crops, settings and history. |
| `IMMISCAN_IMAGE` | Image to run; default `ghcr.io/afalzon/immiscan:latest`. Prefer a published version tag or digest for controlled updates. |

Pre-create the host folders with the correct permissions. Do not run another
automatic photo processor against the same inbox unless you intentionally
want competing processors and both outputs.

```sh
docker compose pull
docker compose up -d
docker compose logs -f
```

Open `http://localhost:8088` on the Docker host. Sign in as **admin**, using
`IMMISCAN_PASSWORD`. The installed version appears beneath the logo on both
the sign-in and main pages.

## Automated configuration

All saved processing settings can be supplied through `.env`, or directly
under `services.immiscan.environment` in Compose. The provided Compose file
also loads `.env` into the container through `env_file`. This is necessary:
Compose's interpolation file alone does not automatically pass every variable
into the application.

**Precedence:** explicitly supplied application settings overwrite saved
settings at **each application startup**, before any profile workers begin.
Unspecified settings retain their saved values. The interface remains editable,
but an edit to an environment-configured setting lasts only until the next
restart. Remove the variable entirely to return control to the interface.
Commented examples in `.env.example` do not enforce settings.

After changing `.env` or Compose, run `docker compose up -d --force-recreate`.
A plain `docker compose restart` reuses the old container environment.
Invalid values, unknown `IMMISCAN_` variables, unsafe paths or conflicting
profiles fail startup rather than silently falling back to another mode.
Configuration is persisted as it is applied, not as one multi-profile
transaction: after an error, correct the configuration and recreate the
container. No processing workers run until all configuration has succeeded.

### Processing environment reference

These variables configure **Admin only**; other profiles do not inherit
Admin's API key or processing preferences.

| Environment variable | Default for a new installation | Accepted value |
| --- | --- | --- |
| `IMMISCAN_MODE` | `manual` | `manual`, `semi`, `automatic`. Automatic requires a server URL and API key. |
| `IMMISCAN_SERVER_NAME` | `Immich` | Display name, 1-80 characters. |
| `IMMISCAN_SERVER_URL` | Empty | HTTP(S) Immich URL without credentials, query or fragment. |
| `IMMISCAN_API_KEY` | Empty | Immich API key; an explicitly empty string clears a saved key. |
| `IMMISCAN_INBOX` | `/input` | Existing container folder inside `/input`, outside other profiles' assigned folders. |
| `IMMISCAN_ORIGINALS` | `/data/originals` | Container output folder inside `/data`, not `/data` itself or `/data/profiles`. |
| `IMMISCAN_CROPPED` | `/data/cropped` | Container output folder with the same restrictions as originals. Output folders cannot overlap. |
| `IMMISCAN_BACKING_ENABLED` | `true` | `true`, `false`, `1`, `0` (boolean words are case-insensitive). |
| `IMMISCAN_BACKING_COLOUR` | `#ff00ff` | Six-digit hex colour; quote it in dotenv/YAML. |
| `IMMISCAN_COLOUR_TOLERANCE` | `55` | Number from 1 to 200. |
| `IMMISCAN_MARGIN` | `0.008` | **Fraction**, -0.3 to 0.2. For example, `0.008` means 0.8%; negative trims edges. |
| `IMMISCAN_MIN_PHOTO_AREA` | `0.04` | **Fraction**, 0.005 to 0.9. For example, `0.04` means 4% of the scan area. |
| `IMMISCAN_DEFAULT_TAGS` | Empty | Comma-separated tags, as in the interface. |
| `IMMISCAN_DEFAULT_DATE` | Empty | Supported capture date, for example `1975`, `1975-06` or `1975-06-12`; see [Capture dates](#capture-dates). |
| `IMMISCAN_DEFAULT_DESCRIPTION` | Empty | Default description, using the same validation as the interface. |
| `IMMISCAN_WATCH_ENABLED` | `true` | Boolean; controls scanner-inbox collection. |
| `IMMISCAN_BLANK_FILTER_ENABLED` | `false` | Boolean; enables blank-crop filtering. |
| `IMMISCAN_BLANK_WHITE_PERCENT` | `98` | Actual percentage, 1-100; decimals are allowed. Not a fraction. |
| `IMMISCAN_RETENTION_MODE` | `imported_all` | `off`, `imported_originals`, `imported_all`, `all`; see [Data cleanup](#data-cleanup). |
| `IMMISCAN_RETENTION_DAYS` | `15` | Integer, 1-36500 days. |

To start in semi-automatic mode without using the settings form:

```dotenv
IMMISCAN_MODE=semi
IMMISCAN_DEFAULT_TAGS='scanned, family'
IMMISCAN_BLANK_FILTER_ENABLED=true
IMMISCAN_BLANK_WHITE_PERCENT=98
```

For fully automatic importing, also set `IMMISCAN_SERVER_URL` and
`IMMISCAN_API_KEY`, then select `IMMISCAN_MODE=automatic`. Test crop settings,
metadata defaults and API permissions with copies before doing this.

### Provisioning profiles and users

Set `IMMISCAN_PROFILES` to a **JSON array**. Each entry accepts `name`, `kind`,
`input_root`, optional `settings`, and, for user accounts, `username` and an
initial `password`. Names match existing profiles case-insensitively.

Readable Compose example (these input subfolders must already exist):

```yaml
services:
  immiscan:
    environment:
      IMMISCAN_PROFILES: >-
        [
          {
            "name": "Family",
            "kind": "open",
            "input_root": "/input/family",
            "settings": {
              "mode": "semi",
              "default_tags": "family",
              "cropped": "processed"
            }
          },
          {
            "name": "Alice",
            "kind": "user",
            "username": "alice",
            "password": "replace-this-temporary-password",
            "input_root": "/input/alice",
            "settings": {
              "mode": "manual",
              "default_description": "Alice scans"
            }
          }
        ]
```

This is a fragment to add to the supplied Compose file, not a complete stack.
Alternatively, put the compact JSON on one single-quoted line in `.env` as
shown in `.env.example`. Do not put real passwords into a committed Compose
file. In Compose YAML, escape literal `$` as `$$`; single-quoted dotenv
values avoid interpolation. Do not set this variable in both places unless
you intentionally want the `environment` value to replace the entire array.

- `kind: "open"` profiles are operated by the logged-in admin. They have no
  username or password. `kind: "user"` accounts have their own login.
- Profile input roots must be distinct, existing subfolders of `/input`.
  They cannot overlap or contain Admin's selected inbox. Configure
  `IMMISCAN_INBOX=/input/admin` if you want a dedicated Admin subfolder.
- `settings` uses the same lower-case keys as the environment table without
  the `IMMISCAN_` prefix. Use real JSON booleans and numbers, not strings
  such as `"false"`. Each profile can have its own `server_url` and `api_key`.
- Absolute paths are container paths. Relative `inbox` paths resolve within
  the profile's assigned input root; relative `originals`/`cropped` paths
  resolve within its generated `/data/profiles/<id>` directory. This lets
  unattended setup choose output subfolders without knowing the generated ID.
- Existing profiles keep their identity, username and assigned input root.
  Changing any of these in a matching entry is rejected. Rename operations
  are not supported by provisioning; a different name creates a new profile.
- A new user requires a 10-256 character temporary password and changes it
  on first login. On subsequent startups, the configured password is **not**
  applied again: it neither resets the account nor invalidates sessions.
  Remove the initial password field from `.env` after setup, then recreate
  the container. Use the admin **Profiles** controls for intentional resets.
- Explicit per-profile settings reapply on startup, just like Admin's
  settings. Omitted settings remain editable and persistent.
- Removing an entry does **not** delete its profile, data or settings.
  Provisioning only creates missing profiles and configures listed ones.
  Back up both `/data` and protected configuration for recovery.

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
| `/volume1/docker/immiscan/data/originals` | `/data/originals` |
| `/volume1/docker/immiscan/data/cropped` | `/data/cropped` |

`SCAN_PATH` and `DATA_PATH` always describe the **Docker daemon host**,
not the computer running your browser. On another Linux host, the equivalent
mapping might be:

```dotenv
SCAN_PATH=/srv/scanner/inbox
DATA_PATH=/srv/immiscan/data
```

The paths inside ImmiScan are still `/input` and `/data`. Relative host paths,
such as `./input`, resolve against the Compose project directory; absolute
paths are less ambiguous in NAS stack managers. Keep the two host directories
separate, with neither nested inside the other.

The provided bind mounts refuse to create missing host directories, helping
catch misspelled paths. Create them on the host first, including profile
subfolders, and grant the configured `PUID`/`PGID` access through host
ownership or NAS ACLs. For example, create `family` and `alice` inside your
actual scanner share, then use `/input/family` and `/input/alice` in profile
configuration. The container creates output subfolders inside the data mount
but does not create scanner/profile input folders.

Both mounts are **read-write**. The input mount needs permission to read,
rename and delete completed scans; the data mount needs permission to create
databases and save images. Do not solve permission errors by making the whole
share world-writable or running the container as root. Retain the non-root
`user` setting and grant access only to these dedicated directories.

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
- For access while away from home, prefer a **VPN** or an SSH tunnel rather
  than publishing the application. See [Remote access choices](#remote-access-choices).

**ImmiScan serves HTTP, not HTTPS.** It does not provide TLS certificates or
encrypt browser traffic itself. Do not forward its HTTP port directly from
your router to the internet.

## Passwords, secrets and security

ImmiScan handles private photographs, account passwords and Immich API keys.
Treat the NAS, Docker host, configuration and backups as sensitive systems.
A login page alone is not a reason to expose an application publicly.

### Protecting the .env file

The `.env` file is a **plaintext configuration file, not an encrypted secret
store**. `IMMISCAN_PASSWORD` is readable by anyone who can read that file.
Compose passes it into the container's environment; host administrators and
people with Docker-management access can also obtain it. File permissions
reduce accidental access, but do not protect it from a compromised host.

- Use a long, unique admin password, preferably generated by a password
  manager. Do not reuse your NAS, email or Immich password.
- Keep `.env` owned by the trusted account that deploys the stack. On a
  Linux host, restrict it to that account:

  ```sh
  chmod 600 .env
  git check-ignore .env
  ```

  The second command checks the ignore rule without displaying the secrets.
  Run these commands from the ImmiScan project directory.
- On a NAS, also check **share permissions and ACLs**. Do not place the
  project/configuration in a public share or allow untrusted users to modify
  its parent directory. POSIX permissions alone may not describe the NAS's
  full access policy.
- The deploying account must be able to read `.env`; `PUID`/`PGID` describe
  the running container user and do not make `.env` confidential.
- This repository excludes `.env` from Git and the Docker build context.
  Those exclusions do **not** encrypt it or protect copies, editor backups,
  synced folders, NAS snapshots or an already-committed secret.
- Never attach `.env`, container environment dumps or unredacted
  `docker compose config` output to an issue or support request. Such output
  can reveal resolved passwords even though `.env` is ignored.
- Keep configuration backups restricted and encrypted where practical.
  Store recovery copies separately from public/shared photo exports.

Be careful with `.env` syntax: Compose can interpret special characters,
including `$`, in unquoted values. A single-quoted value can preserve a
password literally. Use a trusted editor rather than putting a real password
in a command that may enter shell history.

If a password is exposed, **rotate it**; deleting the file or Git commit does
not make the old password safe again. Change `IMMISCAN_PASSWORD` in `.env`
and recreate the container with `docker compose up -d`. Changing the admin
password invalidates existing admin sessions. Reset affected user passwords
through **Profiles**, and revoke/reissue any exposed Immich API keys in Immich.

### Other credentials and stored data

| Secret or data | Where/how it is stored | Protection needed |
| --- | --- | --- |
| Admin password | Plaintext in `.env`, then supplied through the container environment. | Restrict configuration and host/Docker access; use a unique password. |
| User account passwords | Salted password hashes in the profile registry. Initial provisioning passwords also exist in plaintext in `.env`/Compose until removed. | Remove initial provisioning passwords after setup; protect configuration and the database. A stolen hash can still be attacked offline. |
| Immich API keys | Plaintext in each profile's saved settings database. | Treat `/data` and database backups as secrets. Use only the required API permissions. |
| Session-signing key | `/data/.session-key`. | Keep it private and include it in protected backups. |
| Originals, crops and metadata | Profile data directories and the destination Immich library. | Restrict filesystem access, review retention and protect backups. |

The fact that the web interface does not return a saved API key does not
encrypt the database. Keep Docker-management access limited to trusted
administrators. Profiles are workflow separation, not protection against the
NAS administrator.

Temporary user passwords should be shared through a trusted channel. Users
must change them at first sign-in; do not share one user login among unrelated
people. Use **Sign out** on shared devices.

### Remote access choices

**Recommended for occasional access on the go: use a VPN or similar private
access solution.** For example, WireGuard or a private mesh VPN such as
Tailscale lets authorised devices reach your home network without putting the
ImmiScan login page on the public internet. Limit VPN access to the devices,
users and services that actually need it.

| Approach | Guidance |
| --- | --- |
| **Private VPN** | Preferred for personal remote access. Avoid public port forwarding to ImmiScan. Keep the NAS firewall and VPN access rules restrictive. |
| **SSH tunnel** | Useful for occasional access from an SSH-capable device. Keep ImmiScan bound to localhost; connect through the tunnel shown above. |
| **HTTPS reverse proxy, such as Nginx** | A minimum transport-security measure if you deliberately publish a web endpoint. Configure TLS and additional access restrictions; a proxy alone does not make the application safe for the internet. |
| **Cloudflare Tunnel** | Can provide an HTTPS public endpoint without an inbound router port. Use an identity/access policy such as Cloudflare Access, preferably with MFA. A public tunnel URL by itself is still public exposure. |
| **Direct HTTP port forwarding** | Do not use. Passwords, session cookies and photos can cross the network without transport encryption. |

VPNs and SSH tunnels protect their tunnelled connection; they do not
automatically turn ImmiScan's HTTP service into HTTPS or protect every
separate LAN hop. HTTPS is still useful inside a private network, particularly
if that network is not fully trusted.

Cloudflare Tunnel and other managed access services introduce another trusted
provider. Consider how that provider handles your traffic and personal photos,
protect tunnel tokens, and keep its access policies/configuration secure.

### If you choose an HTTPS proxy or tunnel

Public internet exposure is **not recommended without considering the wider
security implications**. An HTTPS reverse proxy or an HTTPS tunnel is a
minimum to consider, not a security guarantee.

Before exposing a hostname:

1. Terminate HTTPS with a valid certificate at the proxy/tunnel endpoint.
   Keep ImmiScan's HTTP backend reachable only by the intended connector or
   proxy, using localhost or a restricted private container/network link.
   If the backend hop crosses an untrusted network, protect that hop too.
2. Prevent clients from bypassing the gateway through the NAS's published
   HTTP port. Do not add a direct router port-forward to port `8088`.
   Review Docker port bindings as well as NAS/router firewall rules.
3. Preserve the public **Host** and **Origin** headers when forwarding
   requests; ImmiScan uses them to validate modifying requests. Do not disable
   those checks to work around a proxy configuration error.
4. When all browser access uses HTTPS, set `IMMISCAN_SECURE_COOKIE=1` in
   `.env` and recreate the container. This marks session cookies for HTTPS;
   it **does not enable HTTPS** in ImmiScan. Direct HTTP sign-in will no longer
   work correctly with this flag enabled.
5. Require an additional gateway access policy where possible, with MFA or
   a narrow allowed-user/IP list. Keep ImmiScan's own login enabled too.
   ImmiScan does not currently provide built-in MFA.
6. Keep the NAS, Docker, ImmiScan, reverse proxy and tunnel connector updated.
   Review access logs, backup protection and how you would revoke access
   after a lost device or leaked credential.
7. Configure proxy upload limits/timeouts for your scans. ImmiScan permits
   up to 100 MiB per browser upload; a smaller gateway limit can reject scans
   before they reach the application.

ImmiScan limits sign-in attempts per connecting IP. Behind a proxy, users may
share one IP and one limit; do not treat this as a complete internet-facing
abuse defence.

If you browse using an `http://` URL over a VPN or an SSH tunnel, leave
`IMMISCAN_SECURE_COOKIE=0` for that HTTP access. The browser's cookie rule
depends on the URL scheme, not whether the underlying connection is tunnelled.
Prefer an HTTPS URL if you want secure cookies enabled.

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

User account passwords are salted hashes; the admin password is supplied
through `.env` as described in [Passwords, secrets and security](#passwords-secrets-and-security).
Sessions expire after 12 hours. Use **Sign out**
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
| Profiles button is missing | Sign in as admin. Verify the deployed version includes profiles and update the image. Users do not see admin controls. |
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

Back up `/data` and protected configuration first. For a prebuilt deployment,
choose a published version in `IMMISCAN_IMAGE` (or keep `latest` for the most
recently published release), then:

```sh
docker compose pull
docker compose up -d
docker compose logs --tail=100 immiscan
```

Pulling an image alone does not update a running container: `up -d` recreates
it with the selected image. Updating the image also does not automatically
update your Compose file or `.env` example; compare release configuration
changes without overwriting your secrets. For source-built deployments, use
the [local source build](#local-source-build) commands after a safe
`git pull --ff-only`; do not overwrite local changes to force an update.

Refresh the browser and check the version beneath the logo. Existing admin
scans/settings remain in the admin profile. Review new defaults, especially
local retention. When upgrading from a read-only scanner mount, update Compose
and folder permissions so successfully copied source files can be cleared.

## Development

### Local source build

Before the first image publication, or when developing changes:

```sh
git clone https://github.com/afalzon/ImmiScan.git
cd ImmiScan
cp .env.example .env
chmod 600 .env
mkdir -p input data
# Edit .env, especially IMMISCAN_PASSWORD and host paths, before starting.
docker compose -f compose.yaml -f compose.build.yaml up -d --build
```

The build override preserves the same mounts and environment configuration,
but builds and runs `immiscan:local` instead of pulling from GHCR. Always
include both files when managing this source-built stack.

### Tests

```sh
docker build -t immiscan:test .
docker run --rm -v "$PWD/tests:/app/tests:ro" immiscan:test \
  python -m unittest discover -s tests -v
```

Tests generate synthetic scans and use a local mock Immich server; no private
images or real credentials are required. The same test command runs in CI.
The screenshots in this guide are captures of the real web UI using
illustrated test images.

### Publishing container images

The **Publish container** GitHub Actions workflow tests images on Linux
AMD64 and ARM64 (ARM64 through QEMU), then publishes a multi-architecture
image to `ghcr.io/afalzon/immiscan`. Publishing uses the repository's
`GITHUB_TOKEN` with package-write permission only in the publishing job.
Normal branches and pull requests run tests without publishing.

Maintainers can publish by pushing a `vX.Y.Z` tag matching
`immiscan.__version__`, or manually dispatching the workflow from `main`.
Only stable numeric `X.Y.Z` versions are accepted. Tags published are
`X.Y.Z` and `latest`. The image contains the application version shown in
the interface. Only trigger this workflow when you intend to publish.

For the first release, ensure GitHub Actions can create the package, then
set the GHCR package visibility to **public** so users can pull without
logging in. Verify both architectures and an anonymous pull before announcing
availability, and update the publication-status notice above. A workflow
file alone does not mean an image has been published.

## Licence

[MIT](LICENSE). Runtime dependencies retain their respective licences.
