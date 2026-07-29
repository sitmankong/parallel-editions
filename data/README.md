# Demo text provenance

The tracked demo library contains four English/Chinese parallel-text cases.
Each edition is stored independently under `demo/sources/`, packaged as EPUB,
and processed by `tools/pipeline/run.py`. The tracked `data/` beads are therefore
LaBSE + Bertalign output, not hand-authored alignment scores. Packaged OEB XHTML,
reviewed structure profiles and quality reports live under `demo/library/jobs/`.

The demos do not assert an original-to-translation direction: `left` and
`right` are reader positions, while every bead is a two-way correspondence.
The classical-text demos use explicit, recorded quality thresholds because
their embedding scores are materially lower than modern prose; low-confidence
links remain marked for review rather than being relabeled as high confidence.

Rebuild all EPUBs and generated artifacts with:

```powershell
.venv\Scripts\python.exe tools\build_demo_library.py `
  --calibre "C:\Program Files\Calibre2\ebook-convert.exe"
```

## The Analects · 論語

- Reader entry: Book I, 學而第一; the generated filename is recorded in
  `manifest.example.json`.
- English: James Legge, *The Chinese Classics*, volume 1 (1861).
- Chinese: the classical text printed with Legge's translation.
- Source: [Project Gutenberg ebook 4094](https://www.gutenberg.org/ebooks/4094).
- Rights: Project Gutenberg marks the ebook public domain in the USA. James
  Legge died in 1897. Punctuation and whitespace were normalized for display.

## Tao Teh King · 道德經

- Reader entries: chapters 1-8, emitted separately by the pipeline.
- English: James Legge, *The Tao Teh King, or the Tao and its Characteristics*
  (1891), [Project Gutenberg ebook 216](https://www.gutenberg.org/ebooks/216).
- Chinese: *道德經*, [Project Gutenberg ebook
  7337](https://www.gutenberg.org/ebooks/7337).
- Rights: both ebooks are marked public domain in the USA. Punctuation and
  whitespace were normalized for display.

## Esop's Fables · 意拾喻言

- Reader entries: *The Dog and the Shadow* and *The Fox and the Grapes*; the
  generated filenames are recorded in `manifest.example.json`.
- Edition: *Esop's Fables written in Chinese by the learned Mun Mooy
  Seen-Shang, and compiled in their present form (with a free and a literal
  translation) by his pupil Sloth [Robert Thom]*, Canton Press Office, 1840.
- Source: [Internet Archive scan](https://archive.org/details/esopsfableswritt00munmrich);
  the two selections are on PDF pages 77-78 and 117 respectively. The
  [Wikimedia Commons record](https://commons.wikimedia.org/wiki/File:Esop%27s_fables_written_in_Chinese_by_the_learned_Mun_Mooy_Seen-Shang_(IA_esopsfableswritt00munmrich).pdf)
  marks the scan public domain.
- Rights: public-domain 1840 edition. The parallel columns were visually
  checked against the scan; capitalization, punctuation and whitespace were
  normalized for display.

## How the web works · 万维网是如何工作的

- Reader entry: *How the web works*; the generated filename is recorded in
  `manifest.example.json`.
- English source: [MDN content at commit
  530c1f54](https://github.com/mdn/content/blob/530c1f54e63834411aa38789b1ac82e3831c4dfa/files/en-us/learn/getting_started_with_the_web/how_the_web_works/index.md).
- Chinese source: [MDN translated
  content](https://github.com/mdn/translated-content/blob/main/files/zh-cn/learn_web_development/getting_started/web_standards/how_the_web_works/index.md),
  whose metadata identifies that English source commit.
- Attribution: MDN contributors.
- License: documentation content is [CC BY-SA 2.5 or
  later](https://developer.mozilla.org/en-US/docs/MDN/Writing_guidelines/Attrib_copyright_license).
  The demo is an adaptation with Markdown, links and images removed, and is
  distributed under the same license.

No additional rights are asserted over the source normalization, generated
EPUB containers or mechanical alignment records in the public-domain demos.
