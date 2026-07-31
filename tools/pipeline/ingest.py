# -*- coding: utf-8 -*-
"""Book-agnostic EPUB ingestion through calibre's Open E-book (OEB) output.

The production pipeline only knows about EPUB/OEB concepts: metadata, manifest,
spine, TOC entries and text blocks.  Edition-specific decisions, when needed,
belong in the generated structure profile rather than in Python code.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import unicodedata
import xml.etree.ElementTree as ET
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import unquote


CALIBRE_MAC = "/Applications/calibre.app/Contents/MacOS/ebook-convert"
CALIBRE_WINDOWS_LOCATIONS = (
    ("ProgramFiles", "Calibre2", "ebook-convert.exe"),
    ("ProgramFiles(x86)", "Calibre2", "ebook-convert.exe"),
    ("LOCALAPPDATA", "Programs", "Calibre", "ebook-convert.exe"),
)
BLOCK_TAGS = {"p", "div", "blockquote", "li", "pre", "h1", "h2", "h3", "h4", "h5", "h6"}
HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}


def _local(tag):
    return tag.rsplit("}", 1)[-1].lower()


def _clean_text(text):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text or "")).strip()


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def _windows_calibre_candidates(environ=None):
    """Yield ebook-convert paths from Calibre's usual Windows install roots."""
    environ = os.environ if environ is None else environ
    for variable, *relative_path in CALIBRE_WINDOWS_LOCATIONS:
        root = environ.get(variable)
        if root:
            yield os.path.join(root, *relative_path)


def find_calibre(explicit=None):
    """Return an ebook-convert executable from explicit and standard locations."""
    candidates = [explicit, shutil.which("ebook-convert")]
    candidates.extend(_windows_calibre_candidates())
    candidates.append(CALIBRE_MAC)
    for candidate in candidates:
        if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return os.path.abspath(candidate)
    raise FileNotFoundError(
        "ebook-convert was not found; install calibre or pass --calibre /path/to/ebook-convert"
    )


def calibre_version(executable):
    proc = subprocess.run(
        [executable, "--version"], check=True, capture_output=True, text=True
    )
    return proc.stdout.splitlines()[0].strip()


def normalize_epub(epub_path, side_dir, calibre=None, force=False):
    """Normalize one EPUB to OEB and return (oeb_dir, provenance record)."""
    epub_path = os.path.abspath(epub_path)
    if not os.path.isfile(epub_path):
        raise FileNotFoundError(epub_path)
    executable = find_calibre(calibre)
    version = calibre_version(executable)
    digest = _sha256(epub_path)
    side_dir = Path(side_dir)
    oeb_dir = side_dir / "oeb"
    record_path = side_dir / "normalization.json"
    wanted = {
        "source": epub_path,
        "sha256": digest,
        "calibre": executable,
        "calibre_version": version,
    }

    if not force and record_path.exists() and oeb_dir.exists():
        with open(record_path, encoding="utf-8") as f:
            current = json.load(f)
        if all(current.get(k) == v for k, v in wanted.items()):
            return str(oeb_dir), current

    side_dir.mkdir(parents=True, exist_ok=True)
    if oeb_dir.exists():
        shutil.rmtree(oeb_dir)
    log_path = side_dir / "calibre.log"
    command = [executable, epub_path, str(oeb_dir), "--verbose"]
    with open(log_path, "w", encoding="utf-8") as log:
        proc = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, text=True)
    if proc.returncode:
        raise RuntimeError("calibre conversion failed; see %s" % log_path)
    record = dict(wanted, command=command, log=str(log_path))
    _write_json(record_path, record)
    return str(oeb_dir), record


def _find_one(root, suffix):
    found = sorted(Path(root).rglob("*" + suffix))
    if not found:
        raise ValueError("no %s file found below %s" % (suffix, root))
    return found[0]


def _relative_href(base_dir, href, root):
    href = unquote(href.split("#", 1)[0])
    return os.path.relpath(os.path.normpath(os.path.join(base_dir, href)), root).replace(os.sep, "/")


def _parse_toc(ncx_path, root):
    tree = ET.parse(ncx_path)
    ncx_root = tree.getroot()
    ncx_dir = os.path.dirname(ncx_path)
    entries = []

    def direct_child(node, name):
        return next((c for c in list(node) if _local(c.tag) == name), None)

    def walk(navpoint, parents):
        label = direct_child(navpoint, "navlabel")
        text_node = None if label is None else next(
            (e for e in label.iter() if _local(e.tag) == "text"), None
        )
        content = direct_child(navpoint, "content")
        title = _clean_text("" if text_node is None else "".join(text_node.itertext()))
        src = "" if content is None else content.attrib.get("src", "")
        href, _, fragment = src.partition("#")
        if href:
            entries.append({
                "title": title or os.path.basename(href),
                "href": _relative_href(ncx_dir, href, root),
                "fragment": unquote(fragment),
                "depth": len(parents),
                "parents": list(parents),
            })
        next_parents = parents + ([title] if title else [])
        for child in list(navpoint):
            if _local(child.tag) == "navpoint":
                walk(child, next_parents)

    navmap = next((e for e in ncx_root.iter() if _local(e.tag) == "navmap"), None)
    if navmap is not None:
        for navpoint in list(navmap):
            if _local(navpoint.tag) == "navpoint":
                walk(navpoint, [])
    return entries


def _parse_document(path):
    """Return leaf-level text blocks and anchor positions in document order."""
    root = ET.parse(path).getroot()
    body = next((e for e in root.iter() if _local(e.tag) == "body"), root)
    blocks, anchors = [], {}
    position = 0

    def visit(node):
        nonlocal position
        position += 1
        here = position
        node_id = node.attrib.get("id") or node.attrib.get("{http://www.w3.org/XML/1998/namespace}id")
        if node_id:
            anchors[node_id] = here
        descendants = [e for e in node.iter() if e is not node and _local(e.tag) in BLOCK_TAGS]
        if _local(node.tag) in BLOCK_TAGS and not descendants:
            text = _clean_text("".join(node.itertext()))
            if text:
                blocks.append({
                    "type": "heading" if _local(node.tag) in HEADING_TAGS else "paragraph",
                    "text": text,
                    "position": here,
                    "element_id": node_id,
                })
            return
        for child in list(node):
            visit(child)

    visit(body)
    if not blocks:
        text = _clean_text("".join(body.itertext()))
        if text:
            blocks.append({"type": "paragraph", "text": text, "position": 0})
    return blocks, anchors


_CN_DIGITS = {"零": 0, "〇": 0, "○": 0, "一": 1, "二": 2, "两": 2, "兩": 2,
              "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000, "万": 10000, "萬": 10000}
_ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}
_EN_SMALL = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_EN_NUMBER_TOKEN = "(?:" + "|".join(sorted(_EN_SMALL, key=len, reverse=True)) + ")"
_EN_NUMBER_EXPR = (_EN_NUMBER_TOKEN +
                   r"(?:[\s-]+(?:" + _EN_NUMBER_TOKEN + r"|hundred|thousand|and))*")
_MATTER_RE = re.compile(
    r"\b(?:foreword|preface|introduction|epigraph|dedication|afterword|acknowledg(?:e)?ments?)\b"
    r"|(?:序言|前言|引言|题辞|題辭|献辞|獻辭|后记|後記|译后记|譯後記|致谢|致謝)", re.I)


def _number(value):
    value = value.strip().lower()
    if value.isdigit():
        return int(value)
    if value and all(c in _ROMAN for c in value):
        total, prev = 0, 0
        for c in reversed(value):
            n = _ROMAN[c]
            total += -n if n < prev else n
            prev = max(prev, n)
        return total
    words = [token for token in re.split(r"[\s-]+", value) if token and token != "and"]
    if words and all(token in _EN_SMALL or token in ("hundred", "thousand") for token in words):
        total, current = 0, 0
        for token in words:
            if token in _EN_SMALL:
                current += _EN_SMALL[token]
            elif token == "hundred":
                current = (current or 1) * 100
            else:
                total += (current or 1) * 1000
                current = 0
        return total + current
    if value and all(c in _CN_DIGITS or c in _CN_UNITS for c in value):
        # Unit-based Chinese numerals (二十二, 一百零三, 一万零一) and digit
        # sequences such as 二〇二四 are both common in EPUB TOCs.
        if not any(c in _CN_UNITS for c in value):
            return int("".join(str(_CN_DIGITS[c]) for c in value))
        total, section, digit = 0, 0, 0
        for c in value:
            if c in _CN_DIGITS:
                digit = _CN_DIGITS[c]
                continue
            unit = _CN_UNITS[c]
            if unit < 10000:
                section += (digit or 1) * unit
            else:
                total += (section + digit or 1) * unit
                section = 0
            digit = 0
        return total + section + digit
    return None


def classify_title(title, has_children=False):
    """Return (unit_type, number) using language-neutral ordering concepts."""
    t = unicodedata.normalize("NFKC", title).strip()
    if _MATTER_RE.search(t):
        return "section", None
    number_expr = r"[ivxlcdm]+|\d+|" + _EN_NUMBER_EXPR
    cn_expr = r"[零〇○一二两兩三四五六七八九十百千万萬\d]+"
    part = re.search(r"\b(?:part|volume)\s+(%s)\b" % number_expr, t, re.I)
    if not part:
        part = re.search(r"第?(%s)[部篇]" % cn_expr, t)
    if part:
        return "part", _number(part.group(1))
    book = re.search(r"\bbook\s+(%s)\b" % number_expr, t, re.I)
    if not book:
        book = re.search(r"第?(%s)卷" % cn_expr, t)
    if not book:
        book = re.search(r"卷(%s)" % cn_expr, t)
    if book:
        return ("part" if has_children else "chapter"), _number(book.group(1))
    chapter = re.search(r"\bchapter\s+(%s)\b" % number_expr, t, re.I)
    if not chapter:
        chapter = re.search(r"第?(%s)章" % cn_expr, t)
    if not chapter:
        chapter = re.match(r"^\s*([ivxlcdm]+|\d+)\s*[.、:：\-]", t, re.I)
    if not chapter:
        chapter = re.fullmatch(r"\s*(%s)\s*" % number_expr, t, re.I)
    if not chapter:
        chapter = re.fullmatch(r"\s*(%s)\s*" % cn_expr, t)
    if chapter:
        return "chapter", _number(chapter.group(1))
    return "section", None


def _looks_like_heading(blocks, title):
    if not blocks or not title:
        return 0
    norm = lambda s: re.sub(r"[^\w\u3400-\u9fff]+", "", s.casefold())
    target = norm(title)
    best = (0.0, 0)
    joined = []
    for i, block in enumerate(blocks[:3], 1):
        if len(block["text"]) > 100:
            break
        joined.append(block["text"])
        candidate = norm(" ".join(joined))
        ratio = SequenceMatcher(None, candidate, target).ratio()
        if candidate in target or target in candidate:
            ratio = max(ratio, 0.9)
        if ratio > best[0]:
            best = (ratio, i)
    return best[1] if best[0] >= 0.45 else 0


def _split_family(href):
    """Return a stable key for calibre ``*_split_NNN`` spine fragments."""
    match = re.search(r"_split_\d+(?=\.[^./]+$)", href, re.I)
    return re.sub(r"_split_\d+(?=\.[^./]+$)", "", href, flags=re.I) if match else None


def _located_block(block, href):
    """Copy an extracted block and retain its stable OEB provenance."""
    result = dict(block)
    result["locator"] = {
        "href": href,
        "position": result.pop("position", 0),
    }
    if result.get("element_id"):
        result["locator"]["element_id"] = result["element_id"]
    result.pop("element_id", None)
    return result


def _plain_blocks(document, href):
    blocks, _anchors = document
    return [_located_block(block, href) for block in blocks]


def _synthetic_title(href, blocks):
    """Give a non-TOC spine document a recognizable review label."""
    for block in blocks:
        text = _clean_text(block.get("text", ""))
        if text and block.get("type") == "heading":
            return text if len(text) <= 160 else text[:157].rstrip() + "..."
    first = next((_clean_text(block.get("text", "")) for block in blocks
                  if _clean_text(block.get("text", ""))), "")
    if first:
        return first[:157].rstrip() + ("..." if len(first) > 157 else "")
    return os.path.splitext(os.path.basename(href))[0]


def parse_oeb(oeb_dir, side=None):
    """Parse normalized OEB into a serializable, auditable book structure."""
    oeb_dir = os.path.abspath(oeb_dir)
    opf_path = str(_find_one(oeb_dir, ".opf"))
    opf_dir = os.path.dirname(opf_path)
    root = ET.parse(opf_path).getroot()
    manifest = {}
    for item in (e for e in root.iter() if _local(e.tag) == "item"):
        item_id, href = item.attrib.get("id"), item.attrib.get("href")
        if item_id and href:
            manifest[item_id] = {
                "href": _relative_href(opf_dir, href, oeb_dir),
                "media_type": item.attrib.get("media-type", ""),
            }
    spine = []
    for ref in (e for e in root.iter() if _local(e.tag) == "itemref"):
        item = manifest.get(ref.attrib.get("idref"))
        if item:
            spine.append(item["href"])
    metadata = {}
    for key in ("title", "language", "creator"):
        node = next((e for e in root.iter() if _local(e.tag) == key), None)
        metadata[key] = _clean_text("" if node is None else "".join(node.itertext()))

    ncx_items = [v["href"] for v in manifest.values()
                 if v["media_type"] == "application/x-dtbncx+xml"]
    toc = _parse_toc(os.path.join(oeb_dir, ncx_items[0]), oeb_dir) if ncx_items else []
    if not toc:
        toc = [{"title": os.path.splitext(os.path.basename(h))[0], "href": h,
                "fragment": "", "depth": 0, "parents": []} for h in spine]

    documents = {}
    for href in sorted(set(spine)):
        path = os.path.join(oeb_dir, href)
        if os.path.isfile(path):
            documents[href] = _parse_document(path)

    usable = [entry for entry in toc if entry["href"] in documents]
    prepared, current_part = [], None
    for idx, entry in enumerate(usable):
        has_children = idx + 1 < len(usable) and usable[idx + 1]["depth"] > entry["depth"]
        unit_type, number = classify_title(entry["title"], has_children)
        parent_part = None
        for parent in reversed(entry["parents"]):
            p_type, p_num = classify_title(parent, has_children=True)
            if p_type == "part":
                parent_part = p_num; break
        if unit_type == "part":
            current_part = number
        part_number = parent_part if parent_part is not None else current_part
        prepared.append(dict(entry, unit_type=unit_type, number=number,
                             part_number=part_number,
                             section_id="%s-s%04d" % (side or "book", idx + 1)))

    entries_by_href = {}
    for entry in prepared:
        entries_by_href.setdefault(entry["href"], []).append(entry)

    # Iterate in spine order rather than TOC order. EPUB navigation documents
    # are allowed to omit content documents, and calibre also splits large
    # documents into ``*_split_NNN`` siblings without adding every sibling to
    # the NCX. Previously those files were parsed into ``documents`` and then
    # silently discarded because only TOC entries produced sections.
    sections, represented, synthetic_ids = [], set(), []
    previous_href = None
    seen_spine = set()
    for spine_index, href in enumerate(spine):
        if href in seen_spine or href not in documents:
            continue
        seen_spine.add(href)
        href_entries = entries_by_href.get(href, [])
        if href_entries:
            all_blocks, anchors = documents[href]
            for entry_index, entry in enumerate(href_entries):
                start_pos = anchors.get(entry["fragment"], -1) if entry["fragment"] else -1
                end_pos = None
                for later in href_entries[entry_index + 1:]:
                    if not later["fragment"]:
                        continue
                    candidate = anchors.get(later["fragment"])
                    if candidate is not None and candidate > start_pos:
                        end_pos = candidate
                        break
                blocks = [dict(block) for block in all_blocks
                          if block["position"] >= start_pos and
                          (end_pos is None or block["position"] < end_pos)]
                blocks = [_located_block(block, href) for block in blocks]
                heading_count = _looks_like_heading(blocks, entry["title"]) \
                    if entry["unit_type"] == "chapter" else 0
                heading_blocks, body_blocks = blocks[:heading_count], blocks[heading_count:]
                sections.append({
                    "id": entry["section_id"],
                    "title": entry["title"],
                    "unit_type": entry["unit_type"],
                    "number": entry["number"],
                    "part_number": entry["part_number"],
                    "depth": entry["depth"],
                    "parents": entry["parents"],
                    "href": href,
                    "fragment": entry["fragment"],
                    "source_hrefs": [href],
                    "origin": "toc",
                    "heading_blocks": heading_blocks,
                    "blocks": body_blocks,
                    "char_count": sum(len(block["text"]) for block in body_blocks),
                })
            represented.add(href)
            previous_href = href
            continue

        blocks = _plain_blocks(documents[href], href)
        if not blocks:
            previous_href = href
            continue

        family = _split_family(href)
        previous_family = _split_family(previous_href) if previous_href else None
        if family and family == previous_family and sections:
            # This is a continuation of the immediately preceding calibre
            # split. It belongs to the last section in that logical document.
            sections[-1]["blocks"].extend(blocks)
            sections[-1]["char_count"] += sum(len(block["text"]) for block in blocks)
            sections[-1].setdefault("source_hrefs", [sections[-1]["href"]]).append(href)
            represented.add(href)
            previous_href = href
            continue

        context = sections[-1] if sections else {}
        section_id = "%s-spine-%04d" % (side or "book", spine_index + 1)
        sections.append({
            "id": section_id,
            "title": _synthetic_title(href, blocks),
            "unit_type": "section",
            "number": None,
            "part_number": context.get("part_number"),
            "depth": context.get("depth", 0),
            "parents": list(context.get("parents", [])),
            "href": href,
            "fragment": "",
            "source_hrefs": [href],
            "origin": "spine",
            "requires_review": True,
            "heading_blocks": [],
            "blocks": blocks,
            "char_count": sum(len(block["text"]) for block in blocks),
        })
        synthetic_ids.append(section_id)
        represented.add(href)
        previous_href = href

    text_documents = {
        href for href, document in documents.items()
        if any(block.get("text", "") for block in document[0])
    }
    unrepresented = [href for href in spine
                     if href in text_documents and href not in represented]
    spine_coverage = {
        "text_documents": len(text_documents),
        "represented": len(text_documents - set(unrepresented)),
        "complete": not unrepresented,
        "unrepresented": unrepresented,
        "synthetic_sections": synthetic_ids,
    }
    return {
        "schema_version": 1,
        "side": side,
        "metadata": metadata,
        "opf": os.path.relpath(opf_path, oeb_dir),
        "spine": spine,
        "spine_coverage": spine_coverage,
        "sections": sections,
    }


def ingest_epub(epub_path, side_dir, side, calibre=None, force=False):
    oeb_dir, provenance = normalize_epub(epub_path, side_dir, calibre, force)
    structure_path = Path(side_dir) / "structure.json"
    structure = parse_oeb(oeb_dir, side)
    structure["source"] = provenance
    _write_json(structure_path, structure)
    return structure
