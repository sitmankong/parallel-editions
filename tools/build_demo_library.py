#!/usr/bin/env python3
"""Build the packaged demo library through the production EPUB pipeline.

The tracked source fixtures contain two independent editions per demo. This
script packages them as small EPUBs, runs the same ingest/structure/alignment
pipeline used by the app, and writes reader JSON plus full OEB artifacts.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path


PROJECT = Path(__file__).resolve().parents[1]
PIPELINE = PROJECT / "tools" / "pipeline"
DATA = PROJECT / "data"
SOURCE_ROOT = PROJECT / "demo" / "sources"
JOB_ROOT = PROJECT / "demo" / "library" / "jobs"
sys.path.insert(0, str(PIPELINE))

import pairing  # noqa: E402
import ingest  # noqa: E402


DEMOS = {
    "analects": {
        "title": "The Analects · 論語",
        "quality": {"min_average_score": 0.45, "max_gap_rate": 0.07},
    },
    "tao-te-ching": {
        "title": "Tao Teh King · 道德經",
        "quality": {"min_average_score": 0.40, "max_gap_rate": 0.10},
    },
    "aesop-1840": {
        "title": "Esop’s Fables · 意拾喻言",
        "quality": {"min_average_score": 0.50, "max_gap_rate": 0.10},
    },
    "mdn-how-web-works": {
        "title": "How the web works · 万维网是如何工作的",
        "quality": {"min_average_score": 0.60, "max_gap_rate": 0.10},
    },
}


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def validate_sources() -> None:
    for book_id in DEMOS:
        for side in ("en", "zh"):
            path = SOURCE_ROOT / book_id / (side + ".json")
            if not path.is_file():
                raise RuntimeError("missing demo source fixture: %s" % path)
            source = json.loads(path.read_text(encoding="utf-8"))
            if source.get("book_id") != book_id or source.get("language") != side:
                raise RuntimeError("invalid demo source identity: %s" % path)
            if not source.get("chapters"):
                raise RuntimeError("demo source has no chapters: %s" % path)


def xhtml_document(language: str, title: str, blocks: list[dict]) -> str:
    rendered = ["<h1>%s</h1>" % html.escape(title)]
    for block in blocks:
        content = "<br/>".join(html.escape(line) for line in block["text"].splitlines())
        tag = "h2" if block["type"] == "heading" else "p"
        css_class = " class=\"step\"" if block["type"] == "step" else ""
        rendered.append("<%s%s>%s</%s>" % (tag, css_class, content, tag))
    return """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="%s" lang="%s">
<head><meta charset="utf-8"/><title>%s</title><link rel="stylesheet" href="styles.css"/></head>
<body>%s</body></html>
""" % (language, language, html.escape(title), "\n".join(rendered))


def build_epub(source_path: Path, output_path: Path) -> None:
    source = json.loads(source_path.read_text(encoding="utf-8"))
    language = source["language"]
    identifier = "parallel-editions-demo:%s:%s" % (source["book_id"], language)
    chapters = source["chapters"]
    manifest_items = []
    spine_items = []
    nav_items = []
    documents = {}
    for ordinal, chapter in enumerate(chapters, 1):
        item_id = "chapter-%03d" % ordinal
        href = item_id + ".xhtml"
        manifest_items.append('<item id="%s" href="%s" media-type="application/xhtml+xml"/>'
                              % (item_id, href))
        spine_items.append('<itemref idref="%s"/>' % item_id)
        nav_items.append('<li><a href="%s">%s</a></li>'
                         % (href, html.escape(chapter["title"])))
        documents[href] = xhtml_document(language, chapter["title"], chapter["blocks"])
    package = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="book-id">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="book-id">%s</dc:identifier><dc:title>%s</dc:title>
<dc:language>%s</dc:language><dc:creator>%s</dc:creator>
<meta property="dcterms:modified">2026-07-29T00:00:00Z</meta>
</metadata><manifest>
<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
<item id="css" href="styles.css" media-type="text/css"/>
%s
</manifest><spine>%s</spine></package>
""" % (html.escape(identifier), html.escape(source["title"]), language,
       html.escape(source["creator"]), "\n".join(manifest_items), "".join(spine_items))
    nav = """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="%s">
<head><title>%s</title></head><body><nav epub:type="toc" id="toc"><h1>%s</h1><ol>%s</ol></nav></body></html>
""" % (language, html.escape(source["title"]), html.escape(source["title"]), "".join(nav_items))
    css = """body{font-family:serif;line-height:1.65;margin:5%% auto;max-width:42rem;padding:0 5%%}
h1{font-size:1.65em;margin:0 0 1.5em}h2{font-size:1.25em;margin:1.8em 0 .7em}
p{margin:0 0 1em}.step{margin-left:1.5em;text-indent:-1.5em}
"""
    container = """<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="EPUB/package.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output_path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        archive.writestr("META-INF/container.xml", container)
        archive.writestr("EPUB/package.opf", package)
        archive.writestr("EPUB/nav.xhtml", nav)
        archive.writestr("EPUB/styles.css", css)
        for href, markup in documents.items():
            archive.writestr("EPUB/" + href, markup)


def run(command: list[str]) -> None:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    subprocess.run(command, cwd=PROJECT, env=env, check=True)


def reviewed_profile(book_id: str) -> None:
    root = JOB_ROOT / book_id / "pipeline" / book_id
    structures = {
        side: json.loads((root / side / "structure.json").read_text(encoding="utf-8"))
        for side in ("en", "zh")
    }
    # Every text-bearing spine section in these minimal EPUBs is intentional
    # body content. Anchoring it also promotes unnumbered/short demo chapters
    # through the same reviewed-structure mechanism used by the app UI.
    candidates = {
        side: [section for section in structures[side]["sections"]
               if section.get("char_count", 0) > 0]
        for side in ("en", "zh")
    }
    if len(candidates["en"]) != len(candidates["zh"]):
        raise RuntimeError("demo chapter counts differ for %s: %d != %d" %
                           (book_id, len(candidates["en"]), len(candidates["zh"])))
    anchors = []
    total = len(candidates["en"])
    for index, (en_section, zh_section) in enumerate(zip(candidates["en"], candidates["zh"])):
        role = "first-last" if total == 1 else "first" if index == 0 else "last" if index == total - 1 else "anchor"
        anchors.append({"en": [en_section["id"]], "zh": [zh_section["id"]], "role": role})
    review = {
        "status": "reviewed",
        "anchors": anchors,
        "included": {"en": [], "zh": []},
        "excluded": {"en": [], "zh": []},
        "no_counterpart": {"en": [], "zh": []},
        "reviewed_at": datetime.now(timezone.utc).isoformat(),
        "notes": "Packaged demo: matching EPUB chapters verified by the demo build.",
    }
    profile = pairing.build_profile(structures["en"], structures["zh"], review=review)
    pairing.require_publishable(profile)
    pairing.write_profile(str(root / "structure-profile.json"), profile)


def prepare_ingest(book_id: str, calibre: str) -> None:
    job_root = JOB_ROOT / book_id
    pipeline_root = job_root / "pipeline" / book_id
    ingest.ingest_epub(job_root / "uploads" / "original.epub",
                       pipeline_root / "en", "en", calibre, force=True)
    ingest.ingest_epub(job_root / "uploads" / "translation.epub",
                       pipeline_root / "zh", "zh", calibre, force=True)


def pipeline_command(book_id: str, calibre: str, prepare_only: bool) -> list[str]:
    spec = DEMOS[book_id]
    upload_root = JOB_ROOT / book_id / "uploads"
    command = [
        sys.executable, "-u", str(PIPELINE / "run.py"),
        "--en", str(upload_root / "original.epub"),
        "--zh", str(upload_root / "translation.epub"),
        "--book-id", book_id,
        "--display-title", spec["title"],
        "--work-dir", str(JOB_ROOT / book_id / "pipeline"),
        "--data-dir", str(DATA),
        "--calibre", calibre,
        "--min-average-score", str(spec["quality"]["min_average_score"]),
        "--max-gap-rate", str(spec["quality"]["max_gap_rate"]),
    ]
    if prepare_only:
        command.extend(["--prepare-only", "--force-ingest", "--force-profile"])
    return command


def sanitize_artifacts(book_id: str) -> None:
    root = JOB_ROOT / book_id / "pipeline" / book_id
    for side in ("en", "zh"):
        side_root = root / side
        for disposable in (side_root / "calibre.log", side_root / "normalization.json"):
            disposable.unlink(missing_ok=True)
        structure_path = side_root / "structure.json"
        structure = json.loads(structure_path.read_text(encoding="utf-8"))
        source = structure.get("source", {})
        source["source"] = "uploads/%s.epub" % ("original" if side == "en" else "translation")
        source["calibre"] = "ebook-convert"
        source.pop("command", None)
        source.pop("log", None)
        write_json(structure_path, structure)
    report_path = root / "report.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    report["inputs"] = {"en": "uploads/original.epub", "zh": "uploads/translation.epub"}
    report["profile"] = "pipeline/%s/structure-profile.json" % book_id
    write_json(report_path, report)


def annotate_reader_data(book_id: str) -> None:
    manifest = json.loads((DATA / "manifest.json").read_text(encoding="utf-8"))
    book = next(item for item in manifest["books"] if item.get("id") == book_id)
    source_docs = [
        json.loads((SOURCE_ROOT / book_id / (side + ".json")).read_text(encoding="utf-8"))
        for side in ("en", "zh")
    ]
    provenance = [item for source in source_docs for item in source.get("provenance", [])]
    rights = list(dict.fromkeys(item.get("rights") for item in provenance if item.get("rights")))
    source_commits = list(dict.fromkeys(
        item.get("source_commit") for item in provenance if item.get("source_commit")))
    sources = []
    for item in provenance:
        for value in ([item.get("source")] if item.get("source") else []):
            sources.append(value)
        for value in (item.get("sources") or {}).values():
            sources.append(value)
    sources = list(dict.fromkeys(sources))
    for chapter in book["chapters"]:
        path = DATA / chapter["file"]
        document = json.loads(path.read_text(encoding="utf-8"))
        meta = document["meta"]
        meta["generated_by"] = "tools/pipeline/run.py"
        meta["source_epubs"] = ["uploads/original.epub", "uploads/translation.epub"]
        meta["quality_profile"] = DEMOS[book_id]["quality"]
        if rights:
            meta["rights"] = " | ".join(rights)
        if sources:
            meta["sources"] = sources
        if len(source_commits) == 1:
            meta["source_commit"] = source_commits[0]
        write_json(path, document)


def write_job(book_id: str) -> None:
    spec = DEMOS[book_id]
    root = JOB_ROOT / book_id
    now = "2026-07-29T00:00:00+00:00"
    write_json(root / "job.json", {
        "schema_version": 1,
        "id": book_id,
        "title": spec["title"],
        "source_language": "en",
        "translation_language": "zh",
        "source_filename": "original.epub",
        "translation_filename": "translation.epub",
        "status": "ready",
        "progress": {"percent": 100, "stage": "Packaged demo is ready"},
        "created_at": now,
        "updated_at": now,
        "log": ["Built by tools/build_demo_library.py through the production pipeline."],
        "alignment": {"engine": "LaBSE + Bertalign", "refine": False},
    })


def sync_manifests() -> None:
    example_path = DATA / "manifest.example.json"
    local_path = DATA / "manifest.json"
    example = json.loads(example_path.read_text(encoding="utf-8"))
    local = json.loads(local_path.read_text(encoding="utf-8-sig"))
    generated = {book["id"]: book for book in local["books"] if book.get("id") in DEMOS}
    for book in example["books"]:
        if book["id"] in generated:
            book["chapters"] = generated[book["id"]]["chapters"]
    example_by_id = {book["id"]: book for book in example["books"]}
    local["books"] = [example_by_id.get(book.get("id"), book) for book in local["books"]]
    write_json(example_path, example)
    write_json(local_path, local)
    referenced = {chapter["file"] for book in example["books"] for chapter in book["chapters"]}
    for book_id in DEMOS:
        for path in (DATA / book_id).glob("*.json"):
            if path.relative_to(DATA).as_posix() not in referenced:
                path.unlink()


def reset_local_demo_chapters() -> None:
    """Make repeated builds replace demo output instead of appending chapters."""
    local_path = DATA / "manifest.json"
    local = json.loads(local_path.read_text(encoding="utf-8-sig"))
    for book in local.get("books", []):
        if book.get("id") in DEMOS:
            book["chapters"] = []
    write_json(local_path, local)


def build(calibre: str) -> None:
    validate_sources()
    reset_local_demo_chapters()
    for book_id in DEMOS:
        source_root = SOURCE_ROOT / book_id
        upload_root = JOB_ROOT / book_id / "uploads"
        build_epub(source_root / "en.json", upload_root / "original.epub")
        build_epub(source_root / "zh.json", upload_root / "translation.epub")
        prepare_ingest(book_id, calibre)
        reviewed_profile(book_id)
        run(pipeline_command(book_id, calibre, prepare_only=False))
        annotate_reader_data(book_id)
        sanitize_artifacts(book_id)
        write_job(book_id)
    sync_manifests()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--calibre", default=shutil.which("ebook-convert"),
                        help="path to Calibre ebook-convert")
    args = parser.parse_args()
    validate_sources()
    calibre = args.calibre
    if not calibre or not Path(calibre).is_file():
        raise SystemExit("ebook-convert was not found; pass --calibre PATH")
    build(str(Path(calibre).resolve()))


if __name__ == "__main__":
    main()
