# Third-party notices

## Bertalign

Parallel Editions includes Bertalign as the Git submodule
`tools/vendor/bertalign`, pinned to upstream commit
`df8c63f51aa203faed9f2fe45ae39e6fca75e667` from
<https://github.com/bfsujason/bertalign>.

Bertalign is developed by its upstream contributors and released under the GNU
General Public License version 3.0. Parallel Editions executes Bertalign's
`corelib.py` and adapts behavior from `bertalign.utils` and
`bertalign.encoder` in `tools/pipeline/bertaligner.py`. Those adaptations and
the combined Parallel Editions software are distributed under GPL-3.0-only.
The complete license text is in the repository-root `LICENSE`; the upstream
copy remains available as `tools/vendor/bertalign/LICENCE` after initializing
the submodule.

Academic citation requested by the upstream project:

> Lei Liu and Min Zhu. “Bertalign: Improved word embedding-based sentence
> alignment for Chinese–English parallel corpora of literary texts.” *Digital
> Scholarship in the Humanities* (2022). <https://doi.org/10.1093/llc/fqac089>

## Demo texts

The packaged demo texts have separate public-domain or CC BY-SA terms. Their
edition-level sources, attribution, transformations, and license terms are
recorded in `data/README.md`. In particular, the adapted MDN demo remains
available under CC BY-SA 2.5 or later and attributes MDN contributors.

Other runtime dependencies and external tools retain their own license terms.
