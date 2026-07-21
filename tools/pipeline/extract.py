# -*- coding: utf-8 -*-
"""Extract chapters from the source EPUBs into text 'blocks' (paragraph / verse-chunk)
with the separator that preceded them, so bead text can reconstruct the chapter verbatim."""
import os, re, html as H, zipfile

PROJECT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BOOK = os.path.join(PROJECT, "book")

PAIRS = {
    "odyssey": {
        "en_epub": f"{BOOK}/The Odyssey/ Homer, _ Wilson, Emily - The Odyssey (2017, W. W. Norton & Company) - libgen.li.epub",
        "zh_epub": f"{BOOK}/The Odyssey/Ao De Xiu Ji (Yang Xian Yi Zhon - [(Gu Xi La )] He Ma.epub",
        "chapters": {
            "book-01": {"title": "卷一",
                        "en_member": "The_Odyssey_split_014.html", "en_kind": "wilson_verse",
                        "zh_member": "index_split_001_split_003.html", "zh_kind": "yang_mixed"},
        },
    },
    "gulag": {
        "en_epub": f"{BOOK}/The Gulag Archipelago/(The Gulag Archipelago 1918-1956  1-7) Aleksandr Solzhenitsyn_ Jordan B. Peterson - The Gulag Archipelago (Vintage Classics)-Vintage Digital (2018).epub",
        "zh_epub": f"{BOOK}/The Gulag Archipelago/古拉格群岛（上中下）.epub",
        "chapters": {
            "part1-ch01": {"title": "第一部 第一章 · 逮捕",
                           "en_member": "OEBPS/part0015.xhtml", "en_kind": "gulag_en",
                           "zh_member": "EPUB/text/ch008.xhtml", "zh_kind": "zh_paras"},
        },
    },
}

def read_member(epub_path, member):
    with zipfile.ZipFile(epub_path) as z:
        raw = z.read(member).decode("utf-8")
    m = re.search(r"<body.*?>(.*)</body>", raw, re.S | re.I)
    return m.group(1) if m else raw

def clean(s):
    s = re.sub(r"<sup\b[^>]*>.*?</sup>", "", s, flags=re.S)  # drop footnote markers
    s = re.sub(r"<[^>]+>", "", s)
    return H.unescape(s)

# ---- per-edition adapters: return list of blocks [{text, sep, is_verse}] ----

def wilson_verse(body):
    """One block: the whole book's verse, lines joined by \\n, marginal numbers stripped."""
    lines = []
    for x in re.findall(r"<blockquote\b[^>]*>.*?</blockquote>", body, re.S):
        t = re.sub(r"\s{3,}\d+\s*$", "", clean(x)).strip()
        if t:
            lines.append(t)
    return [{"text": "\n".join(lines), "sep": "", "is_verse": True}]

def yang_mixed(body):
    """Verse proem lines + prose paragraphs; skip the '卷N' title paragraph."""
    ps = [clean(x).strip() for x in re.findall(r"<p\b[^>]*>.*?</p>", body, re.S)]
    ps = [p for p in ps if p]
    if ps and re.match(r"^卷[一二三四五六七八九十]+$", ps[0]):
        ps = ps[1:]
    blocks, prev_verse = [], None
    for p in ps:
        is_verse = len(p) < 40
        sep = "" if not blocks else ("\n\n" if prev_verse is not None and prev_verse != is_verse else "\n")
        blocks.append({"text": p, "sep": sep, "is_verse": is_verse})
        prev_verse = is_verse
    return blocks

def gulag_en(body):
    """Innermost divs; drop leading short title divs ('Chapter 1', 'Arrest')."""
    divs = [clean(d).strip() for d in re.findall(r"<div\b[^>]*>((?:(?!</?div).)*?)</div>", body, re.S)]
    divs = [d for d in divs if d]
    while divs and len(divs[0]) < 60:
        divs.pop(0)
    return [{"text": d, "sep": "" if i == 0 else "\n\n", "is_verse": False} for i, d in enumerate(divs)]

def zh_paras(body):
    ps = [clean(x).strip() for x in re.findall(r"<p\b[^>]*>.*?</p>", body, re.S)]
    ps = [p for p in ps if p]
    return [{"text": p, "sep": "" if i == 0 else "\n\n", "is_verse": False} for i, p in enumerate(ps)]

KINDS = {"wilson_verse": wilson_verse, "yang_mixed": yang_mixed,
         "gulag_en": gulag_en, "zh_paras": zh_paras}

def extract_chapter(pair, chapter):
    cfg = PAIRS[pair]
    ch = cfg["chapters"][chapter]
    en_blocks = KINDS[ch["en_kind"]](read_member(cfg["en_epub"], ch["en_member"]))
    zh_blocks = KINDS[ch["zh_kind"]](read_member(cfg["zh_epub"], ch["zh_member"]))
    return {"title": ch["title"], "en_blocks": en_blocks, "zh_blocks": zh_blocks}
