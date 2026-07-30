# Desktop packaging

Parallel Editions is packaged as two runtime components:

- **Core**: the Reader, library, EPUB import/structure review, human review and
  Syncthing writer-lock integration. It has no third-party Python dependency.
- **Alignment Engine**: the optional PyTorch, LaBSE and Bertalign sidecar. The
  LaBSE weights are not embedded and are downloaded by Sentence Transformers on
  first use.

The source-tree workflow remains supported. A packaged Core locates an engine
beside the application, in an `engine/` subdirectory, through
`PARALLEL_EDITIONS_ALIGNER`, or under the per-user application data directory.
Ollama refinement is off by default and is enabled explicitly with
`--enable-refinement`.

Core continues to use the system browser for its local-only UI; no Chromium or
Electron runtime is bundled. Calibre remains an external prerequisite for EPUB
import. A branded public release should add `.icns` and `.ico` artwork to the
PyInstaller and Inno Setup configurations; current smoke packages use the
platform/PyInstaller default icon.

## Build environments

Build each artifact on its target operating system and CPU architecture. Use
Python 3.11 or newer. Do not build from a working tree containing uncommitted
private library data: `packaging/stage_assets.py` includes only Git-tracked demo
resources, but release builds should still start from a clean checkout.

Create separate environments so the Core build cannot accidentally collect ML
packages:

```bash
python3.11 -m venv .venv-core-build
.venv-core-build/bin/pip install -r requirements/core.txt -r requirements/build.txt

python3.11 -m venv .venv-aligner-build
.venv-aligner-build/bin/pip install -r requirements/aligner.txt -r requirements/build.txt
```

Install the hardware-appropriate PyTorch wheel into the Alignment environment.
`tools/setup_venv.py --venv .venv-aligner-build` can prepare it, although that
script also refreshes all Alignment requirements.

## macOS

Build a small Core DMG:

```bash
PYTHON_BIN=.venv-core-build/bin/python packaging/macos/build.sh core
```

Build the Alignment Engine archive from the Alignment environment:

```bash
PYTHON_BIN=.venv-aligner-build/bin/python packaging/macos/build.sh aligner
```

For a Core-only installation, extract the resulting
`ParallelEditionsAligner` folder and rename/move that folder to:

```text
~/Library/Application Support/Parallel Editions/engine/
```

Core also accepts an explicit sidecar path through `--alignment-engine` or the
`PARALLEL_EDITIONS_ALIGNER` environment variable.

Build a full offline DMG after preparing one environment containing both build
and Alignment dependencies:

```bash
PYTHON_BIN=.venv-aligner-build/bin/python packaging/macos/build.sh full
```

For release signing, set `APPLE_SIGN_IDENTITY` to a Developer ID Application
identity. Set `APPLE_NOTARY_PROFILE` to a `notarytool` keychain profile to submit
and staple the DMG. Unsigned local builds are suitable only for smoke testing.

## Windows

From PowerShell in a Core build environment:

```powershell
packaging\windows\build.ps1 -Target core -Python .venv-core-build\Scripts\python.exe
```

From an Alignment build environment:

```powershell
packaging\windows\build.ps1 -Target aligner -Python .venv-aligner-build\Scripts\python.exe
```

Alignment and full builds require the Bertalign Git submodule. If the checkout
was not cloned recursively, initialize it first:

```powershell
git submodule update --init --recursive
```

`-Target full` builds both folders and lets the Inno Setup script offer the
Alignment Engine as an optional installer component. If Inno Setup 6 is present,
the script creates a per-user installer under `dist\installer`; otherwise it
leaves the PyInstaller folders under `dist\`.

Smoke-test a generated installer, including silent install, launch, sidecar
discovery and uninstall:

```powershell
packaging\windows\smoke_installer.ps1 -Installer dist\installer\*.exe -IncludeAligner
```

Release executables and the installer must be Authenticode-signed after the build.

The `Package Desktop` GitHub Actions workflow produces unsigned Windows and
macOS smoke artifacts on version tags or manual dispatch. Treat those artifacts
as build validation until a signing job with protected release credentials is
added.

## Runtime storage

Packaged Core builds never write into `Program Files` or the `.app` bundle:

- Windows: `%LOCALAPPDATA%\Parallel Editions\`
- macOS: `~/Library/Application Support/Parallel Editions/`
- Linux development builds: `$XDG_DATA_HOME/parallel-editions/`

The existing `--library-root` option overrides these defaults for a portable
Syncthing library. Bundled demo data is copied only when missing; an existing
manifest or reader file is never overwritten.

Immutable `.pebook` files used by the optional Cloud Content Library are cached
under `cloud-cache` in the same per-user application-data root. The cache is not
part of a portable Syncthing library. `--cloud-cache` overrides the location.
Supabase project configuration can be supplied with `--supabase-url` and
`--supabase-key`, or the corresponding `PARALLEL_EDITIONS_SUPABASE_URL` and
`PARALLEL_EDITIONS_SUPABASE_KEY` environment variables. Only a publishable/anon
key may be distributed with Core; never package a Supabase service-role key.
When both public values are available during a build (including through the
machine-local `.env.local`), asset staging generates `cloud-config.json` inside
the packaged resources. The dotenv file itself is never copied. GitHub release
builds read the same values from repository variables with those names.

The packaged Alignment Engine stores first-use Hugging Face downloads outside
the executable at `models/huggingface` below the same application-data root.
Model weights therefore survive application upgrades and are never synchronized
as part of a portable library.

## Release checklist

1. Run the complete offline test suite.
2. Build Core in an environment with no ML packages.
3. Smoke-test Core on a clean OS account with no Python installed.
4. Build and probe the engine with `parallel-editions-aligner --capabilities`.
5. Test CPU/MPS/CUDA packages separately where offered.
6. Test upgrade and uninstall without deleting the per-user library.
7. Sign, notarize where applicable, and verify signatures.
