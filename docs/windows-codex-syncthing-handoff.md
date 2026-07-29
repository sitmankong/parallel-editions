# Windows Codex handoff: Syncthing cross-device validation

Copy this entire document into the Codex task running on the Windows device.
The task is validation and device setup only. Do not merge `main`, rewrite Git
history, or modify the production library.

## Context from the MacBook

- GitHub repository: `https://github.com/sitmankong/parallel-editions.git`
- Remote feature branch: `origin/codex/syncthing-library`
- Tested implementation commit: `<REWRITTEN_COMMIT>`
- Mac Syncthing version: `2.1.2`
- Mac Syncthing Device ID:
  `<SYNCTHING_DEVICE_ID_REMOVED>`
- Mac development test folder (its operational identifiers predate the Parallel
  Editions rename and must not be changed without reconfiguring Syncthing):
  - Folder ID: `parallel-editions-library-test`
  - Label: `Parallel Editions Library Test`
  - Path on Mac: `/path/to/ParallelEditionsLibrary-Test`
  - Size when seeded: about 192 KiB
  - Folder type: Send & Receive
  - Versioning: Staggered, 30 days
- Mac production folder exists separately as
  `parallel-editions-library`. **Do not request, share, edit, or test against
  that production folder in this task.**
- The Mac app is stopped and its writer lock is clear. Syncthing itself is
  running as a login service.

The feature adds:

- `--library-root`, deriving portable `data/` and `jobs/` directories;
- synchronized `.parallel-editions-writer.json` and legacy-compatible
  `.translation-reader-writer.json` advisory locks;
- `--read-only` mode that rejects every mutating API operation;
- `--force-library-lock` for an explicitly confirmed stale lock;
- read-only UI treatment;
- a Syncthing `.stignore` template and operating guide.

The lock prevents ordinary double-writes after synchronization. It cannot
coordinate two devices that are both offline or partitioned, so never force a
lock while another writer may exist.

## Safety rules

1. Do not put the Git checkout inside a Syncthing folder and do not sync `.git/`.
2. Do not use the production Syncthing folder during this validation.
3. Do not use `git reset --hard`, delete user data, or discard an existing dirty
   Windows worktree.
4. Do not use `--force-library-lock` unless the user explicitly confirms every
   other writable app has stopped and Syncthing is Up to Date.
5. Start with an empty Windows directory for the offered test folder. Do not
   merge it with a separately created library.
6. Do not commit, push, open a PR, or merge changes found during testing unless
   the user separately authorizes a fix.

## Phase 1: check out the exact feature candidate

First inspect the Windows checkout:

```powershell
git status -sb
git remote -v
```

If it is clean and points at the expected repository:

```powershell
git fetch origin
git switch codex/syncthing-library
git pull --ff-only origin codex/syncthing-library
git rev-parse HEAD
git merge-base --is-ancestor <REWRITTEN_COMMIT> HEAD
```

If the local branch does not exist, create it tracking the remote branch:

```powershell
git switch --track -c codex/syncthing-library origin/codex/syncthing-library
```

If the worktree is dirty, stop and report the files instead of changing branch.
The final ancestry command must exit successfully; branch HEAD may be newer than
`<REWRITTEN_COMMIT>` because this handoff document is a follow-up commit.

Run the repository tests before configuring private data:

```powershell
$env:PYTHONPATH = (Resolve-Path 'tools\pipeline').Path
$env:PYTHONUTF8 = '1'
.venv\Scripts\python.exe -m unittest discover -s tools\pipeline -p 'test*.py'
```

Expected result from the Mac candidate: 34 tests pass. If the Windows virtual
environment does not exist, follow `README.md` / `tools\setup_venv.py` to create
it, then rerun the tests. Calibre and Ollama are not required for the initial
read-only sync smoke test.

## Phase 2: install and pair Syncthing on Windows

Install the current official Syncthing for Windows using an available official
installer or package manager, then start it for the current user. Keep its web
GUI bound to localhost. Report:

- installed Syncthing version;
- Windows Device ID;
- whether automatic startup is enabled;
- local GUI address, normally `http://127.0.0.1:8384`.

Add the Mac as a remote device using the Device ID above. The Mac must then
accept the Windows device. If approval has not happened, stop at this point and
give the Windows Device ID to the user so they can return it to the Mac Codex or
approve it in the Mac Syncthing UI.

After the Mac shares `parallel-editions-library-test`, accept only that folder
on Windows. Recommended empty path:

```text
%USERPROFILE%\ParallelEditionsLibrary-Test
```

Use:

- Folder type: Send & Receive;
- Watch for Changes: enabled;
- Ignore Permissions: enabled for the Windows/macOS pair;
- Staggered File Versioning: 30 days.

Syncthing does not synchronize `.stignore`. After the Git branch is checked out,
copy the tracked template into the Windows test-library root:

```powershell
Copy-Item config\syncthing.stignore `
  "$env:USERPROFILE\ParallelEditionsLibrary-Test\.stignore"
```

Wait until both devices report **Up to Date**. Verify the test library contains:

```text
data\manifest.json
data\analects\ch01.json
data\tao-te-ching\ch01.json (through ch08.json)
data\aesop-1840\no-5-the-dog-and-the-shadow.json
data\aesop-1840\no-19-the-fox-and-the-grapes.json
data\mdn-how-web-works\how-the-web-works.json
jobs\
```

Do not manually create or copy those generated reader files on Windows; they
must arrive through Syncthing. Their full OEB demo publications are supplied by
the Git checkout under `demo\library\jobs\`.

## Phase 3: Windows read-only smoke test

Start the app against the synchronized test root:

```powershell
.venv\Scripts\python.exe tools\app.py `
  --library-root "$env:USERPROFILE\ParallelEditionsLibrary-Test" `
  --read-only
```

Verify:

1. The terminal reports `Parallel Editions (read-only)`.
2. The library page shows a `Read-only device` indicator.
3. The four reusable demo entries appear and open as complete EPUB publications
   with headings and paragraph structure preserved.
4. Navigating manually to `#import` returns to the library with a read-only
   message.
5. `GET /api/config` reports `"read_only": true`.
6. `GET /api/books` reports `"read_only": true`.
7. Neither `.parallel-editions-writer.json` nor the compatibility
   `.translation-reader-writer.json` is created in read-only mode.
8. A mutating API request, if tested, returns HTTP 423 rather than modifying
   the library.

Stop the app cleanly after the checks.

## Phase 4: writer-lock validation on the test library

Only continue after Syncthing is Up to Date and no Mac Parallel Editions
process is using the test library.

Start one writable Windows instance:

```powershell
.venv\Scripts\python.exe tools\app.py `
  --library-root "$env:USERPROFILE\ParallelEditionsLibrary-Test"
```

Verify `.parallel-editions-writer.json` and its legacy-compatible
`.translation-reader-writer.json` both appear and contain the Windows host, PID,
token, and start time. Without stopping the first instance, try a second
writable instance on another port:

```powershell
.venv\Scripts\python.exe tools\app.py `
  --library-root "$env:USERPROFILE\ParallelEditionsLibrary-Test" `
  --port 8877 `
  --no-open-browser
```

The second process must exit with code 2 and explain that the library is already
writable. Do not use `--force-library-lock`.

Stop the first instance cleanly. Verify the writer-lock file disappears, then
wait for Syncthing to become Up to Date so the deletion reaches the Mac.

The final cross-device rejection test requires coordination: while a Windows
writer lock is present and synchronized, the Mac writable app should refuse to
start. Ask the user to return to the Mac Codex for that coordinated step rather
than attempting to operate the Mac from Windows.

## Required report back

Return a concise report containing:

- checked-out branch and full commit SHA;
- automated test result;
- Syncthing version and Windows Device ID;
- chosen Windows test-library path;
- pairing and Up to Date status;
- read-only smoke-test results;
- local writer-lock test results;
- any Syncthing conflict files or case-sensitivity warnings;
- whether the coordinated Mac rejection test is ready to run;
- confirmation that the production folder and `main` were untouched.
