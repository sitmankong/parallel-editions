# Parallel Editions

Align an original book with its translation, then read the matched editions side
by side. The current ingestion format is EPUB: calibre normalizes both books to
OEB, the OPF spine and TOC become auditable structure JSON, and chapter pairing
is stored as editable data rather than Python rules. The alignment output powers
the parallel reading view in `reader.html`.

![Parallel Editions showing the bilingual Analects EPUB with alignment review](docs/images/reader-demo.png)

Here, book-agnostic means there are no title- or author-specific code paths. The
current pipeline is still intentionally English/Chinese-specific, expects a
usable EPUB spine/TOC, and may need an edited structure profile for unnumbered,
abridged, or substantially reordered editions.

## Local app

Prerequisites are Python 3.11 or newer, Git with submodule support, and
[Calibre](https://calibre-ebook.com/) for EPUB normalization. Clone and prepare
the project with:

```bash
git clone --recurse-submodules https://github.com/sitmankong/parallel-editions.git
cd parallel-editions
python tools/setup_venv.py
```

The normal product flow is then available through one local application:

```powershell
.venv\Scripts\python.exe tools\app.py `
  --calibre "C:\Program Files\Calibre2\ebook-convert.exe" `
  --device cuda
```

This runs deterministic LaBSE/Bertalign without a local LLM. Add
`--enable-refinement --ollama-model <model>` only when an Ollama refinement pass
is wanted.

It opens `http://127.0.0.1:8765/` and provides:

1. a persistent library and **Import new book** wizard;
2. original/translation EPUB uploads and language metadata;
3. Structure Review for boundaries, hard anchors, exclusions and
   no-counterpart sections;
4. explicit structure confirmation;
5. a background Bertalign job, with optional Ollama refinement and chapter
   progress;
6. quality-gated publication and a direct **Start reading** action.

Uploaded EPUBs and job state stay under `work/app-library/` and remain local.
Successful reader output goes to `data/`. The first product version supports an
English original with a Chinese translation.

## Desktop packaging

The distribution layout separates the lightweight **Core** application from the
optional **Alignment Engine**. Core contains the Reader, library, structure and
human-review flows, but no PyTorch or LaBSE dependency. Platform-specific engine
packages add Bertalign/LaBSE only on machines that perform alignment; model
weights remain a first-use download. Ollama is not part of either package and
refinement is disabled unless Core starts with `--enable-refinement`.

PyInstaller specifications, Windows Inno Setup input, the macOS DMG builder,
dependency groups and clean-build instructions are in
[`packaging/README.md`](packaging/README.md). Packaged applications store their
default writable library in the operating system's per-user application-data
directory. `--library-root` continues to select a portable Syncthing library.

> [!WARNING]
> This is a local-only application. Its HTTP server has no authentication,
> authorization, TLS, rate limiting, or hardening for hostile uploads. Keep the
> default `--host 127.0.0.1`; do not bind it to `0.0.0.0`, expose its port to a
> LAN or the public internet, or process EPUB files you do not trust. Remote
> deployment is not a supported configuration, even behind a reverse proxy.

For a private library shared between Windows and macOS with Syncthing, keep the
Git checkout separate and start the app with a portable root:

```bash
.venv/bin/python tools/app.py --library-root "/path/to/ParallelEditionsLibrary"
```

This places both reader data and full-EPUB job artifacts under that root. A
synchronized writer lock prevents the normal case of two devices modifying the
library at once; secondary devices can use `--read-only`. See the complete
[Syncthing setup and migration guide](docs/syncthing.md).

## Cloud Content Library

The optional Cloud Content Library provides a Kindle-style alternative to
folder replication. A finished bilingual publication is uploaded once as an
immutable reader package; signed-in devices see its catalog entry and download
the content only when requested. Downloaded books remain available offline,
while reading position, appearance, alignment-review decisions and manual
alignment corrections synchronize as small records.

Original EPUBs, normalization output, model artifacts and alignment logs are
not uploaded. Existing local-only and Syncthing modes continue to work when no
cloud provider is configured. The first provider uses Supabase Auth, Postgres
and private Storage with per-user Row Level Security. Setup, SQL migration,
package boundaries and Free-plan notes are documented in the
[Cloud Content Library guide](docs/cloud-content-library.md).

The reading view uses the calibre-normalized OEB publication as its source of
truth. It walks the complete OPF spine on both sides, renders the original XHTML
(including images, headings, notes and edition-only pages), and adds sentence
alignment as a visual overlay. Text excluded from alignment remains available in
the section selector and is marked as outside alignment, so missing or incorrect
coverage is visible instead of being silently cut from the book. Existing books
without stored OEB work artifacts continue to use the legacy generated-JSON view.

The reader's **Appearance** panel provides Paper, Sepia, Mist and Night color
schemes; separate English and Chinese font choices; and controls for font size,
line height, paragraph spacing, page margin and text width. Preferences are saved
in the browser and applied to the complete XHTML publication on both sides, not
only to the alignment overlay. **Reset** restores the book-reading defaults.

Low-confidence links can be verified without leaving the reading view. Select a
yellow passage, or use **Review** to jump to the next unreviewed link, then choose
**Looks right**, **Needs fix**, or **Later**. Verified links return to normal text
(green appears only while selected), while flagged links remain red. The review
panel stays open after a decision so an accidental confirmation can be reverted
with **Undo confirmation** (or `U`); a past decision can also be reopened by
selecting that passage again. Decisions are saved in a separate review ledger
under the active job root. The default location is
`work/app-library/.alignment-reviews/`; with `--library-root` it is the synchronized
`jobs/.alignment-reviews/` directory. The ledger never overwrites generated
alignment JSON, and content fingerprints prevent stale decisions from being
applied after an alignment changes. Read-only devices display synchronized
decisions but cannot confirm, flag, or undo them.

Inline alignment edits are stored separately under `.alignment-corrections/`
and synchronize through the Cloud Content Library as a versioned ledger. The
cloud record contains only corrected bilingual groups plus a fingerprint of the
immutable baseline; it does not upload EPUBs, pipeline output or local paths.
A device applies a newer ledger only when that fingerprint matches its installed
publication, and a synchronized reset restores the generated alignment.

## Pipeline CLI

Requirements: calibre, the project virtual environment, and optionally an
OpenAI-compatible local server such as Ollama for low-confidence refinement.

Create or update the environment with hardware detection. NVIDIA systems get
the CUDA wheel, Macs retain MPS support, and other machines use the CPU wheel:

```bash
python tools/setup_venv.py
```

```bash
.venv/bin/python tools/pipeline/run.py \
  --en "/path/to/english.epub" \
  --zh "/path/to/chinese.epub" \
  --book-id my-book \
  --review-structure \
  --refine \
  --llm-model qwen3.5:9b
```

On a first run, `--review-structure` opens a local-only Structure Review page.
Select one or a contiguous range of chapters on each side, then drag either
selection onto its counterpart (or use **Map selected**) to create 1:1, 1:N,
N:1, or N:M hard mapping groups. Mark the first and last body groups, and mark
front/back matter as excluded or edition-only body sections as no-counterpart.
The chapter/ID jump fields keep long books navigable without large dropdowns.
Selecting chapters shows their opening sentences immediately; saved hard
mappings and inferred pairs each provide an expandable bilingual text preview.
Saving a reviewed profile closes the page and the pipeline continues. Human
mappings are hard constraints: automatic monotonic pairing only runs in the
intervals between them.

Refinement defaults to deterministic generation (`--llm-temperature 0`). The
retry prompt includes the rejected output and validation error, so retries are
still distinct. Use `--llm-temperature 0.15` to trade reproducibility for more
variation when evaluating a local model.

The Ollama client also overrides model-level repetition controls with
`--llm-presence-penalty 0` and `--llm-repeat-penalty 1`. Alignment JSON repeats
the same keys for every group, so chat-oriented repetition penalties can cause
otherwise capable models to omit groups or sentence indices.

Useful first runs:

```bash
# Extract structure and write an unreviewed draft without loading LaBSE.
.venv/bin/python tools/pipeline/run.py --en EN.epub --zh ZH.epub \
  --book-id my-book --prepare-only

# Review that prepared job later. This blocks until "confirm and continue".
.venv/bin/python tools/pipeline/structure_review.py work/my-book

# Align one chapter pair listed in work/my-book/structure-profile.json.
.venv/bin/python tools/pipeline/run.py --en EN.epub --zh ZH.epub \
  --book-id my-book --chapter ch01
```

Generated structure and provenance live under `work/<book-id>/`. In particular,
`structure-profile.json` is the data boundary for book-specific exceptions. Its
schema records review status, first/last/general anchors, manually included body
sections, exclusions, no-counterpart sections, derived pairs and diagnostics. Use `--force-profile`
to rebuild it as a draft; add `--structure-llm` if numbering cannot pair all
sections inside reviewed anchor intervals.

For editions whose internal chapter boundaries differ, an optional
`review.alignment_anchors` list can constrain sentence alignment inside a
reviewed pair. Each entry identifies a `pair_id` and corresponding OEB paragraph
locators (`href` plus `position`) on both sides. The pipeline resolves these to
sentence boundaries and runs Bertalign independently between consecutive
anchors. These paragraph anchors are preserved by Structure Review; its reader
selection UI is intentionally deferred until the interval behaviour has been
validated on real mismatched editions.

An explicitly reviewed abridged translation can set
`review.alignment_policy.coverage` to `abridged`. In that mode links below
`--loose-below` are emitted as visible one-sided gaps instead of questionable
translation pairs, and excessive coverage gaps are reported as a warning.
Linked-bead quality and zero-confidence checks still block publication.

Unreviewed structure, incomplete body coverage, zero-confidence structure
pairs, a fixed non-zero chapter-number offset, or abnormal cross-edition length
ratios block publishing. Sentence alignment is also staged until its overall
unpaired sentence-unit rate is at most 2% and mean linked-bead score is at least 0.75 (configurable with
`--max-gap-rate` and `--min-average-score`). A blocked run still writes an
auditable `report.json`, but does not update reader chapters or the manifest.

Reader data is written to `data/<book-id>/` and `data/manifest.json` is updated.
Private generated books remain ignored by Git. Four reusable English/Chinese
demos are packaged as minimal EPUB pairs and built through this same pipeline:
*The Analects*, *Tao Teh King*, the 1840 parallel edition of *Esop's Fables*,
and MDN's *How the web works*. Their source fixtures, normalized OEB XHTML,
reviewed structure profiles, pipeline-generated beads and quality reports are
tracked so a fresh checkout uses the full-publication Reader rather than the
legacy flat JSON view. Rebuild instructions, provenance and license terms are
documented in [`demo/README.md`](demo/README.md) and
[`data/README.md`](data/README.md).
For a live walkthrough, `tools/demo_showcase.py --launch` creates an isolated,
resettable library with separate examples for EPUB import, chapter pairing,
alignment generation and parallel reading; see the staged demo instructions in
[`demo/README.md`](demo/README.md).
Use `--data-dir` and `--work-dir` to keep a trial run outside the repository.
When refinement is enabled, `report.json` records every baseline window, model
response, validation error, score and acceptance decision for later review.

When refinement is enabled, Ollama is the default LLM provider. The native API
is used with thinking disabled, JSON-constrained output and a generation token
cap. On an 8 GB Mac, the 6.6 GB
`qwen3.5:9b` model spills most layers to CPU and is not practical for a full-book
refine pass; `qwen3.5:4b` uses the same interface and is the sensible local fallback.

## Tests

```bash
PYTHONPATH=tools/pipeline .venv/bin/python -m unittest discover \
  -s tools/pipeline -p 'test*.py'
```

On Windows PowerShell, use the virtual environment's Windows executable and set
the import path before the tests:

```powershell
$env:PYTHONPATH = (Resolve-Path 'tools\pipeline').Path
$env:PYTHONUTF8 = '1'
.venv\Scripts\python.exe -m unittest discover -s tools\pipeline -p 'test*.py'
```

## License and attribution

Parallel Editions software is licensed under the
[GNU General Public License v3.0 only](LICENSE). It incorporates and adapts
parts of [Bertalign](https://github.com/bfsujason/bertalign), which is also
GPL-3.0 licensed. Exact integration notes and upstream attribution are in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Demo texts are not relicensed as project code. The classical selections are
public domain, while the MDN adaptation remains CC BY-SA 2.5 or later; see
[data/README.md](data/README.md) for source-by-source provenance and terms.
