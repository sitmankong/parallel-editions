# Translation Reader

Align an English EPUB with its Chinese translation and generate the JSON used by
`reader.html`. The production pipeline is book-agnostic: calibre normalizes both
EPUBs to OEB, the OPF spine and TOC become auditable structure JSON, and chapter
pairing is stored as editable data rather than Python rules.

## Run

Requirements: calibre, the project virtual environment, and optionally an
OpenAI-compatible local server such as Ollama for low-confidence refinement.

```bash
.venv/bin/python tools/pipeline/run.py \
  --en "/path/to/english.epub" \
  --zh "/path/to/chinese.epub" \
  --book-id my-book \
  --refine \
  --llm-model qwen3.5:9b
```

Useful first runs:

```bash
# Inspect structure and chapter pairing without loading LaBSE.
.venv/bin/python tools/pipeline/run.py --en EN.epub --zh ZH.epub \
  --book-id my-book --prepare-only

# Align one chapter pair listed in work/my-book/structure-profile.json.
.venv/bin/python tools/pipeline/run.py --en EN.epub --zh ZH.epub \
  --book-id my-book --chapter ch01
```

Generated structure and provenance live under `work/<book-id>/`. In particular,
`structure-profile.json` is the data boundary for book-specific exceptions. It
can be edited and reused without changing code. Use `--force-profile` to rebuild
it; add `--structure-llm` if numbering/order cannot pair all chapters and Ollama
should propose the remaining pairs. If a partial deterministic profile already
exists, combine it with `--force-profile --structure-llm` to regenerate it.

Reader data is written to `data/<book-id>/` and `data/manifest.json` is updated.
Use `--data-dir` and `--work-dir` to keep a trial run outside the repository.

Ollama is the default LLM provider. The native API is used with thinking disabled,
JSON-constrained output and a generation token cap. On an 8 GB Mac, the 6.6 GB
`qwen3.5:9b` model spills most layers to CPU and is not practical for a full-book
refine pass; `qwen3.5:4b` uses the same interface and is the sensible local fallback.

## Tests

```bash
PYTHONPATH=tools/pipeline .venv/bin/python -m unittest \
  tools.pipeline.test_ingest_pairing
.venv/bin/python tools/pipeline/test_refine.py
```
