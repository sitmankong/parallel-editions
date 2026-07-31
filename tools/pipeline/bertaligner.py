# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-only
# Portions are adapted from Bertalign. See THIRD_PARTY_NOTICES.md.
"""Bertalign's two-step DP driven directly via corelib (bypasses the Bertalign class,
whose __init__ calls googletrans for language detection). We do our own LaBSE
embedding (CUDA/MPS if available) and compute a per-bead confidence score the original
tool does not expose: cosine(LaBSE(src group), LaBSE(tgt group))."""
import os, sys, types, importlib.util
import numpy as np

LABSE_MODEL = "sentence-transformers/LaBSE"
LABSE_REVISION = "836121a0533e5664b21c7aacc5d22951f2b8b25b"

if bool(getattr(sys, "frozen", False)):
    VENDOR = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(__file__)),
                          "engine", "vendor", "bertalign", "corelib.py")
else:
    VENDOR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "vendor", "bertalign", "bertalign", "corelib.py")

class _NumpyIndexFlatIP:
    """Drop-in for faiss.IndexFlatIP — real faiss segfaults on macOS when loaded
    next to torch (duplicate OpenMP runtimes). A few hundred sentences need no ANN."""
    def __init__(self, dim):
        self.vecs = None
    def add(self, v):
        self.vecs = np.asarray(v)
    def search(self, q, k):
        sim = np.asarray(q) @ self.vecs.T
        I = np.argsort(-sim, axis=1)[:, :k]
        D = np.take_along_axis(sim, I, axis=1)
        return D.astype(np.float32), I.astype(np.int64)

def _load_corelib():
    fake = types.ModuleType("faiss")
    fake.IndexFlatIP = _NumpyIndexFlatIP
    sys.modules["faiss"] = fake                  # corelib's `import faiss` gets the shim
    with open(VENDOR, encoding="utf-8") as f:
        src = f.read()
    src = src.replace("cache=True", "cache=False")   # dynamic module name breaks numba's disk cache
    mod = types.ModuleType("bt_corelib")
    exec(compile(src, VENDOR, "exec"), mod.__dict__)
    return mod

def _yield_overlaps(lines, num_overlaps):        # ported from bertalign.utils
    lines = [(l.strip() or "BLANK_LINE") for l in lines]
    for overlap in range(1, num_overlaps + 1):
        out = ["PAD"] * min(overlap - 1, len(lines))
        for ii in range(len(lines) - overlap + 1):
            out.append(" ".join(lines[ii:ii + overlap]))
        for line in out:
            yield line[:10000]

class Aligner:
    def __init__(self, device=None):
        import torch
        from sentence_transformers import SentenceTransformer
        if device is None:
            if torch.cuda.is_available():
                device = "cuda"
            else:
                device = "mps" if torch.backends.mps.is_available() else "cpu"
        self.device = device
        self.model = SentenceTransformer(
            LABSE_MODEL, revision=LABSE_REVISION, device=device,
            local_files_only=os.environ.get("HF_HUB_OFFLINE") == "1")
        self.core = _load_corelib()

    def _transform(self, sents, num_overlaps):   # ported from bertalign.encoder
        overlaps = list(_yield_overlaps(sents, num_overlaps))
        vecs = self.model.encode(overlaps, show_progress_bar=False)
        dim = vecs.size // (len(sents) * num_overlaps)
        vecs.resize(num_overlaps, len(sents), dim)
        lens = np.array([len(l.encode("utf-8")) for l in overlaps])
        lens.resize(num_overlaps, len(sents))
        return vecs, lens

    def align(self, src_sents, tgt_sents, max_align=5, top_k=3, win=5, skip=-0.1):
        """src/tgt: flattened sentence strings. Returns [(src_idx_list, tgt_idx_list), ...]."""
        core = self.core
        src_num, tgt_num = len(src_sents), len(tgt_sents)
        src_vecs, src_lens = self._transform(src_sents, max_align - 1)
        tgt_vecs, tgt_lens = self._transform(tgt_sents, max_align - 1)
        char_ratio = np.sum(src_lens[0, :]) / np.sum(tgt_lens[0, :])

        D, I = core.find_top_k_sents(src_vecs[0, :], tgt_vecs[0, :], k=top_k)
        f_types = core.get_alignment_types(2)
        f_w, f_path = core.find_first_search_path(src_num, tgt_num)
        f_ptr = core.first_pass_align(src_num, tgt_num, f_w, f_path, f_types, D, I)
        f_align = core.first_back_track(src_num, tgt_num, f_ptr, f_path, f_types)

        s_types = core.get_alignment_types(max_align)
        s_w, s_path = core.find_second_search_path(f_align, win, src_num, tgt_num)
        s_ptr = core.second_pass_align(src_vecs, tgt_vecs, src_lens, tgt_lens,
                                       s_w, s_path, s_types, char_ratio, skip,
                                       margin=True, len_penalty=True)
        return core.second_back_track(src_num, tgt_num, s_ptr, s_path, s_types)

    def score_beads(self, beads, src_sents, tgt_sents):
        """Confidence per bead: cosine of normalized LaBSE embeddings of each side's join."""
        pairs = [(i, " ".join(src_sents[k] for k in b[0]), " ".join(tgt_sents[k] for k in b[1]))
                 for i, b in enumerate(beads) if b[0] and b[1]]
        scores = [0.0] * len(beads)
        if pairs:
            texts = [p[1] for p in pairs] + [p[2] for p in pairs]
            vecs = self.model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
            n = len(pairs)
            for j, (i, _, _) in enumerate(pairs):
                scores[i] = float(np.dot(vecs[j], vecs[n + j]))
        return scores
