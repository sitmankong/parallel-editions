# -*- coding: utf-8 -*-
"""Turn extracted blocks into sentences [{text, sep}] such that
''.join(sep + text for each sentence) reconstructs the chapter verbatim.
`text` may contain \\n (verse lines); embedding uses a flattened copy."""
import re

_ZH_SENT = re.compile(r"[^。！？；…]*(?:[。！？；…]+[”’\"'」』）】]*|$)")

def split_zh_block(text):
    """Split one Chinese paragraph on terminal punctuation, absorbing closing quotes."""
    out, pos = [], 0
    for m in _ZH_SENT.finditer(text):
        s = m.group(0)
        if not s:
            continue
        out.append((m.start(), m.end()))
        pos = m.end()
    if pos < len(text):
        out.append((pos, len(text)))
    # merge any zero-length / whitespace-only fragments into the previous span
    spans = []
    for a, b in out:
        if text[a:b].strip():
            spans.append([a, b])
        elif spans:
            spans[-1][1] = b
    return spans

_EN_INNER = re.compile(r"[.!?…][”’\"')\]]*\s+(?=[A-Z“‘\"'])")

def _resplit_long(flat, a, b, limit=280):
    """Split unusually long quoted spans internally at terminal punctuation."""
    if b - a <= limit:
        return [[a, b]]
    out, start = [], a
    for m in _EN_INNER.finditer(flat, a, b):
        cut = m.start() + len(m.group(0).rstrip())   # keep punctuation + closing quotes
        out.append([start, cut])
        start = m.end()
    out.append([start, b])
    return [s for s in out if flat[s[0]:s[1]].strip()]

def split_en_block(text, segmenter):
    """Sentence spans over a block whose \\n are treated as spaces for splitting."""
    flat = text.replace("\n", " ")
    spans, cursor = [], 0
    for sent in segmenter.segment(flat):
        s = sent.strip()
        if not s:
            continue
        i = flat.index(s[:40], cursor) if len(s) >= 40 else flat.index(s, cursor)
        j = i + len(s)
        spans.extend(_resplit_long(flat, i, j))
        cursor = j
    return spans

def segment(blocks, lang, en_segmenter=None):
    """blocks -> sentences [{text, sep}]; concat(sep+text) == concat(block.sep+block.text)."""
    sents = []
    for blk in blocks:
        text = blk["text"]
        spans = split_zh_block(text) if lang == "zh" else split_en_block(text, en_segmenter)
        if not spans:
            continue
        prev_end = 0
        for k, (a, b) in enumerate(spans):
            sep = (blk["sep"] if k == 0 else "") + text[prev_end:a]
            sent = {"text": text[a:b], "sep": sep}
            if blk.get("locator"):
                sent["locator"] = dict(blk["locator"], start=a, end=b)
            if blk.get("section_id"):
                sent["section_id"] = blk["section_id"]
            sents.append(sent)
            prev_end = b
        if prev_end < len(text):                    # trailing whitespace → keep on last sentence
            sents[-1]["text"] += text[prev_end:]
            if sents[-1].get("locator"):
                sents[-1]["locator"]["end"] = len(text)
    return sents

def flat_for_embed(sent_text):
    return re.sub(r"\s+", " ", sent_text).strip()

def verify_roundtrip(blocks, sents):
    want = "".join(b["sep"] + b["text"] for b in blocks)
    got = "".join(s["sep"] + s["text"] for s in sents)
    assert got == want, "segmentation lost characters: %d vs %d" % (len(got), len(want))
