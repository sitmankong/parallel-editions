# -*- coding: utf-8 -*-
"""Local, single-job Structure Review UI used before expensive alignment."""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import threading
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pairing


HERE = (os.path.join(getattr(sys, "_MEIPASS"), "engine")
        if bool(getattr(sys, "frozen", False)) else os.path.dirname(os.path.abspath(__file__)))
HTML_PATH = os.path.join(HERE, "structure-review.html")


def _summary(structure):
    candidates = {s["id"] for s in pairing._chapters(structure)}
    return {
        "metadata": structure.get("metadata", {}),
        "sections": [{
            "id": s["id"], "title": s["title"], "unit_type": s["unit_type"],
            "number": s.get("number"), "part_number": s.get("part_number"),
            "char_count": s["char_count"], "candidate": s["id"] in candidates,
            "preview": pairing.opening_preview(s),
        } for s in structure["sections"]],
    }


def review_profile(profile_path, en_structure, zh_structure, open_browser=True, client=None):
    """Serve the editor, block until reviewed save, and return the saved profile."""
    with open(HTML_PATH, encoding="utf-8") as f:
        html = f.read().encode("utf-8")
    if os.path.exists(profile_path):
        with open(profile_path, encoding="utf-8") as f:
            profile = json.load(f)
    else:
        profile = pairing.build_profile(en_structure, zh_structure)

    token = secrets.token_urlsafe(24)
    state = {"en": _summary(en_structure), "zh": _summary(zh_structure),
             "profile": profile, "token": token}
    result = {"profile": None}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _json(self, status, payload):
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/":
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(html)
            elif self.path == "/api/state":
                self._json(200, state)
            else:
                self.send_error(404)

        def do_POST(self):
            if self.path not in ("/api/preview", "/api/save"):
                self.send_error(404)
                return
            if self.headers.get("X-Review-Token") != token:
                self._json(403, {"error": "invalid local review token"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length > 1024 * 1024:
                    raise ValueError("review payload is too large")
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                review = pairing.normalize_review(payload.get("review"))
                if self.path == "/api/save" and review["status"] == "reviewed":
                    review["reviewed_at"] = datetime.now(timezone.utc).isoformat()
                proposed = pairing.build_profile(en_structure, zh_structure, client, review)
                if self.path == "/api/save":
                    if review["status"] == "reviewed":
                        pairing.require_publishable(proposed)
                    pairing.write_profile(profile_path, proposed)
                    state["profile"] = proposed
                    if review["status"] == "reviewed":
                        result["profile"] = proposed
                self._json(200, {"profile": proposed, "saved": self.path == "/api/save"})
                if result["profile"] is not None:
                    threading.Thread(target=self.server.shutdown, daemon=True).start()
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                self._json(400, {"error": str(exc)})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    url = "http://127.0.0.1:%d/" % server.server_address[1]
    print("── structure review: %s" % url)
    print("   confirm first/last anchors, exclusions and no-counterpart sections")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n   structure review cancelled")
    finally:
        server.server_close()
    if result["profile"] is None:
        raise RuntimeError("structure review ended without a reviewed profile")
    return result["profile"]


def main():
    ap = argparse.ArgumentParser(description="Review one prepared structure profile")
    ap.add_argument("job_dir", help="work/<book-id> directory containing en/zh/structure.json")
    ap.add_argument("--no-open-browser", action="store_true")
    args = ap.parse_args()
    job_dir = os.path.abspath(args.job_dir)
    with open(os.path.join(job_dir, "en", "structure.json"), encoding="utf-8") as f:
        en_structure = json.load(f)
    with open(os.path.join(job_dir, "zh", "structure.json"), encoding="utf-8") as f:
        zh_structure = json.load(f)
    review_profile(os.path.join(job_dir, "structure-profile.json"),
                   en_structure, zh_structure, not args.no_open_browser)


if __name__ == "__main__":
    main()
