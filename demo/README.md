# Packaged full-EPUB demos

The four public demos exercise the same publication path as an imported book:

1. `sources/<book-id>/en.json` and `zh.json` hold independent edition text and
   semantic blocks;
2. `tools/build_demo_library.py` packages those fixtures as minimal EPUBs;
3. Calibre normalizes each EPUB to OEB XHTML;
4. the normal structure review schema records the verified chapter mappings;
5. `tools/pipeline/run.py` runs LaBSE + Bertalign and emits reader beads and a
   quality report;
6. the app reads the packaged job artifacts through its normal full-publication
   endpoints, preserving headings, paragraphs and source locators.

No LLM refinement is used, so the checked-in artifacts are deterministic for a
given Calibre, LaBSE and Bertalign version. The source EPUBs and generated job
artifacts are intentionally small and contain only the public-domain or
CC BY-SA demo selections documented in `data/README.md`.

## Staged product demo

Create a separate, resettable library with one example at each product stage:

```powershell
.venv\Scripts\python.exe tools\demo_showcase.py --launch `
  --calibre "C:\Program Files\Calibre2\ebook-convert.exe" `
  --device cuda
```

The command rebuilds `work/demo-showcase/` from the complete tracked artifacts,
then starts the app with that library. It does not modify `demo/library/` or the
tracked reader data. The initial presentation state is:

1. **Import EPUB:** use the two Analects files written to
   `work/demo-showcase/import-samples/`;
2. **Pair chapters:** Tao Teh King opens in Structure Review with a draft map;
3. **Generate alignment:** How the web works has confirmed structure and is
   ready for **Run alignment analysis**;
4. **Read:** Esop's Fables is complete and opens in the parallel Reader.

Run the same command before another presentation to discard changes made inside
the showcase and restore these four starting points. To prepare the library
without starting the app, omit `--launch`.

On Windows:

```powershell
$env:PYTHONUTF8='1'
.venv\Scripts\python.exe tools\build_demo_library.py `
  --calibre "C:\Program Files\Calibre2\ebook-convert.exe"
```

On macOS or Linux, when `ebook-convert` is on `PATH`:

```bash
PYTHONUTF8=1 .venv/bin/python tools/build_demo_library.py
```
