# Syncthing library

Use Git to synchronize the application and Syncthing to synchronize the private
library. Do not add the Git checkout itself as a Syncthing folder.

## Layout

Create one portable folder on each device. The paths may be different, but the
Syncthing Folder ID must be the same.

```text
TranslationReaderLibrary/
├── .translation-reader-writer.json  # present while a writable app is open
├── .stignore
├── data/
│   ├── manifest.json
│   └── <book-id>/
└── jobs/
    ├── .alignment-reviews/
    │   └── <book-id>.json
    └── <book-id>/
        ├── job.json
        ├── uploads/
        └── pipeline/
```

Both `data/` and `jobs/` are required. `data/` contains the catalog and aligned
reader JSON. `jobs/` contains the uploaded EPUBs, reviewed structure, normalized
OEB documents, images, human **Looks right** / **Needs fix** decisions, and other
context required by the complete-EPUB reader. Alignment decisions are stored in
`jobs/.alignment-reviews/`, so they follow the same writer-lock and synchronization
rules as every other library mutation.

## First-device migration

1. Stop Translation Reader on every device.
2. Create an empty `TranslationReaderLibrary` folder on the first device.
3. Copy the current `data/` into `TranslationReaderLibrary/data/`.
4. Copy the current app job root (normally `work/app-library/`) into
   `TranslationReaderLibrary/jobs/`.
5. Copy `config/syncthing.stignore` to
   `TranslationReaderLibrary/.stignore`.
6. Start the app against the portable root and verify the library before adding
   the folder to other devices.

macOS example, using non-destructive copies:

```bash
mkdir -p "$HOME/TranslationReaderLibrary/data" "$HOME/TranslationReaderLibrary/jobs"
rsync -a data/ "$HOME/TranslationReaderLibrary/data/"
rsync -a work/app-library/ "$HOME/TranslationReaderLibrary/jobs/"
cp config/syncthing.stignore "$HOME/TranslationReaderLibrary/.stignore"
```

PowerShell example:

```powershell
New-Item -ItemType Directory -Force D:\TranslationReaderLibrary\data
New-Item -ItemType Directory -Force D:\TranslationReaderLibrary\jobs
Copy-Item data\* D:\TranslationReaderLibrary\data -Recurse
Copy-Item work\app-library\* D:\TranslationReaderLibrary\jobs -Recurse
Copy-Item config\syncthing.stignore D:\TranslationReaderLibrary\.stignore
```

If the app was previously started with a custom `--job-root`, copy that directory
instead of `work/app-library/`. Do not merge separately modified libraries during
initial setup; seed the first device, then let Syncthing populate the others.

## Syncthing settings

On the first device, add `TranslationReaderLibrary` as a folder and share it with
the other device IDs. Accept the folder on each other device using an empty local
directory.

Recommended settings:

- Folder Type: **Send & Receive** on computers that may become the writer.
- Watch for Changes: enabled.
- File Versioning: **Staggered**, with a 30-90 day maximum age.
- Ignore Permissions: useful for mixed Windows/macOS libraries.
- Start Syncthing automatically on the Windows desktop so it can act as the
  always-available peer.

Public discovery and relays help devices find each other through NAT. Relays do
not store an offline copy of the library; at least two devices must overlap
online for a transfer to happen. Device-to-device content remains encrypted.

See the official Syncthing documentation for [folder
types](https://docs.syncthing.net/users/foldertypes), [file
versioning](https://docs.syncthing.net/users/versioning), and [security
properties](https://docs.syncthing.net/users/security).

## Running the app

Writable mode acquires the synchronized library lock:

```bash
.venv/bin/python tools/app.py \
  --library-root "$HOME/TranslationReaderLibrary"
```

```powershell
.venv\Scripts\python.exe tools\app.py `
  --library-root "D:\TranslationReaderLibrary"
```

Other devices may serve the same synchronized library without changing it:

```bash
.venv/bin/python tools/app.py \
  --library-root "$HOME/TranslationReaderLibrary" \
  --read-only
```

Read-only mode disables import, structure edits, alignment runs, cancellation,
alignment-review decisions, and interrupted-job recovery. It can display
synchronized alignment-review history, and it does not create or replace a
writer lock.

Before changing the writer device:

1. Stop the writable Translation Reader process.
2. Wait until Syncthing reports **Up to Date** on both devices. This propagates
   the deletion of `.translation-reader-writer.json` and all book changes.
3. Pull the same application revision from Git on the new writer.
4. Start writable mode on the new writer.

If a process crashed, the writer lock intentionally remains. After confirming
that no other device is running writable mode and Syncthing is Up to Date, take
over explicitly:

```bash
.venv/bin/python tools/app.py \
  --library-root "$HOME/TranslationReaderLibrary" \
  --force-library-lock
```

The lock is advisory. No file-sync system can prevent two disconnected devices
from both believing they are the writer before their lock files meet. Never use
`--force-library-lock` merely to bypass an active writer, and resolve any
`sync-conflict` files before continuing.

## Backup and recovery

Syncthing is replication, not backup: deletions are also replicated. Staggered
versioning retains files replaced by changes received from another device, but
does not archive a device's own local edit. Keep a separate periodic backup, or
add a backup machine/NAS as a Receive Only folder.

Browser appearance and last-position values currently remain in each browser's
local storage. They are not part of the synchronized library.
