# -*- coding: utf-8 -*-
"""Local web application for importing, reviewing, aligning and reading EPUBs."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import json
import mimetypes
import ntpath
import os
import platform
import posixpath
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
import zipfile
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse


APP_NAME = "Parallel Editions"
APP_VERSION = "0.1.0"
PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FROZEN = bool(getattr(sys, "frozen", False))
RESOURCE_ROOT = os.path.join(getattr(sys, "_MEIPASS", PROJECT), "resources") if FROZEN else PROJECT
PIPELINE_DIR = os.path.join(PROJECT, "tools", "pipeline")
PACKAGED_DEMO_JOB_ROOT = os.path.join(RESOURCE_ROOT, "demo", "library", "jobs")
PACKAGED_READER_DATA = os.path.join(RESOURCE_ROOT, "data")
PACKAGED_CLOUD_CONFIG = os.path.join(RESOURCE_ROOT, "cloud-config.json")
sys.path.insert(0, PIPELINE_DIR)

import ingest  # noqa: E402
import emit  # noqa: E402
import pairing  # noqa: E402
import cloud_library  # noqa: E402
import alignment_backend  # noqa: E402


MAX_UPLOAD_BYTES = 512 * 1024 * 1024
JOB_SCHEMA_VERSION = 1
SUPPORTED_PAIR = ("en", "zh")
LANGUAGES = [
    {"code": "en", "label": "English"},
    {"code": "zh", "label": "中文"},
]
LOCAL_ENV_KEYS = {
    "PARALLEL_EDITIONS_SUPABASE_URL",
    "PARALLEL_EDITIONS_SUPABASE_KEY",
    "PARALLEL_EDITIONS_CLOUD_BUCKET",
    "PARALLEL_EDITIONS_ALIGNMENT_BACKEND",
    "PARALLEL_EDITIONS_ALIGNMENT_CLOUD_URL",
}
LIBRARY_LOCK_NAME = ".parallel-editions-writer.json"
LEGACY_LIBRARY_LOCK_NAMES = (".translation-reader-writer.json",)


class LibraryReadOnlyError(RuntimeError):
    """Raised when a mutating operation is attempted by a read-only app."""


class LibraryLockError(RuntimeError):
    """Raised when another synced device owns the portable library."""


class AlignmentUnavailableError(RuntimeError):
    """Raised when this Core installation has no Alignment Engine."""


def user_data_root(system=None, environ=None, home=None):
    """Return the writable per-user application directory for packaged builds."""
    system = system or platform.system()
    environ = environ or os.environ
    if system == "Windows":
        home = ntpath.abspath(ntpath.expanduser(home or "~"))
        base = environ.get("LOCALAPPDATA") or environ.get("APPDATA")
        return ntpath.join(base or home, APP_NAME)
    home = posixpath.abspath(posixpath.expanduser(home or "~"))
    if system == "Darwin":
        return posixpath.join(home, "Library", "Application Support", APP_NAME)
    base = environ.get("XDG_DATA_HOME") or posixpath.join(home, ".local", "share")
    return posixpath.join(base, "parallel-editions")


def seed_packaged_reader_data(destination, source=PACKAGED_READER_DATA):
    """Copy missing bundled demo data into a writable library without overwrites."""
    if not os.path.isdir(source):
        return
    for root, _, files in os.walk(source):
        relative_root = os.path.relpath(root, source)
        target_root = destination if relative_root == "." else os.path.join(destination, relative_root)
        os.makedirs(target_root, exist_ok=True)
        for filename in files:
            target = os.path.join(target_root, filename)
            if not os.path.exists(target):
                shutil.copy2(os.path.join(root, filename), target)


def alignment_engine_command(explicit=None, frozen=FROZEN):
    """Resolve the optional sidecar, retaining the source-tree workflow for developers."""
    if explicit:
        path = os.path.abspath(os.path.expanduser(explicit))
        return [path] if os.path.isfile(path) else None
    configured = os.environ.get("PARALLEL_EDITIONS_ALIGNER")
    if configured:
        path = os.path.abspath(os.path.expanduser(configured))
        return [path] if os.path.isfile(path) else None
    if not frozen:
        script = os.path.join(PIPELINE_DIR, "run.py")
        dependencies = ("numpy", "numba", "sentence_transformers")
        ready = os.path.isfile(script) and all(importlib.util.find_spec(name)
                                               for name in dependencies)
        return [sys.executable, "-u", script] if ready else None

    executable_dir = os.path.dirname(os.path.abspath(sys.executable))
    names = (["ParallelEditionsAligner.exe", "parallel-editions-aligner.exe"]
             if os.name == "nt" else ["parallel-editions-aligner", "Parallel Editions Aligner"])
    candidates = [os.path.join(executable_dir, name) for name in names]
    candidates.extend(os.path.join(executable_dir, "engine", name) for name in names)
    if platform.system() == "Darwin":
        app_resources = os.path.abspath(os.path.join(executable_dir, "..", "Resources", "engine"))
        candidates.extend(os.path.join(app_resources, name) for name in names)
    engine_dir = os.path.join(user_data_root(), "engine")
    candidates.extend(os.path.join(engine_dir, name) for name in names)
    candidates.extend(os.path.join(engine_dir, "ParallelEditionsAligner", name)
                      for name in names)
    return next(([path] for path in candidates if os.path.isfile(path)), None)


def alignment_engine_capabilities(command):
    """Probe an installed Alignment Engine without starting model work."""
    if not command:
        return None
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.run(
        list(command) + ["--capabilities"], check=True, capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=30,
        creationflags=creationflags)
    result = json.loads(proc.stdout)
    if result.get("schema_version") != 1:
        raise ValueError("unsupported Alignment Engine capability schema")
    return result


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def load_local_environment(paths=None, environ=None):
    """Load allowlisted cloud settings for source-tree development only.

    Existing process variables always win. This intentionally is not a general
    dotenv implementation: arbitrary keys, interpolation and shell syntax are
    ignored so a project file cannot modify unrelated process behavior.
    """
    environ = environ if environ is not None else os.environ
    paths = list(paths or [os.path.join(PROJECT, ".env.local"),
                           os.path.join(PROJECT, ".env")])
    loaded = {}
    for path in paths:
        try:
            with open(path, encoding="utf-8-sig") as handle:
                lines = handle.readlines()
        except FileNotFoundError:
            continue
        for raw in lines:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = (item.strip() for item in line.split("=", 1))
            if key not in LOCAL_ENV_KEYS or key in environ:
                continue
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            environ[key] = value
            loaded[key] = value
    return loaded


def load_packaged_cloud_config(path=PACKAGED_CLOUD_CONFIG, environ=None):
    """Load the public Supabase client settings embedded by the release build."""
    environ = environ if environ is not None else os.environ
    try:
        with open(path, encoding="utf-8-sig") as handle:
            config = json.load(handle)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, TypeError) as exc:
        raise ValueError("packaged cloud configuration is invalid") from exc
    mapping = {
        "url": "PARALLEL_EDITIONS_SUPABASE_URL",
        "publishable_key": "PARALLEL_EDITIONS_SUPABASE_KEY",
        "bucket": "PARALLEL_EDITIONS_CLOUD_BUCKET",
    }
    loaded = {}
    for config_key, environment_key in mapping.items():
        value = config.get(config_key)
        if value and environment_key not in environ:
            environ[environment_key] = str(value)
            loaded[environment_key] = str(value)
    return loaded


def slug(value):
    out = re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")
    return out[:48] or "book"


def atomic_json(path, value):
    path = os.path.abspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # A fixed ``.tmp`` name can collide with another process, and Windows may
    # briefly deny replacement while antivirus/indexing software has either
    # file open. Use a unique sibling and retry sharing/permission failures;
    # the destination remains untouched until one replace succeeds.
    temporary = "%s.%d.%d.%s.tmp" % (
        path, os.getpid(), threading.get_ident(), uuid.uuid4().hex)
    try:
        with open(temporary, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(12):
            try:
                os.replace(temporary, path)
                return
            except PermissionError:
                if attempt == 11:
                    raise
                time.sleep(min(0.01 * (2 ** attempt), 0.25))
    finally:
        try:
            os.remove(temporary)
        except OSError:
            pass


class LibraryWriterLock:
    """Advisory writer lock replicated with a Syncthing library folder.

    The lock prevents normal accidental double-writes after devices have
    synchronized. Like every file-based lock, it cannot coordinate devices
    that are concurrently offline; callers must still wait for Syncthing to
    report Up to Date before changing writers.
    """

    def __init__(self, library_root):
        self.library_root = os.path.abspath(library_root)
        self.path = os.path.join(self.library_root, LIBRARY_LOCK_NAME)
        self.paths = [self.path] + [
            os.path.join(self.library_root, name)
            for name in LEGACY_LIBRARY_LOCK_NAMES
        ]
        self.token = uuid.uuid4().hex
        self.record = {
            "schema_version": 1,
            "token": self.token,
            "device": socket.gethostname() or "unknown-device",
            "pid": os.getpid(),
            "started_at": utc_now(),
        }
        self.acquired = False

    @staticmethod
    def _read(path):
        try:
            with open(path, encoding="utf-8") as handle:
                return json.load(handle)
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            return {"device": "an unknown device", "pid": "?"}

    def _current(self):
        for path in self.paths:
            current = self._read(path)
            if current:
                return current
        return None

    @staticmethod
    def _describe(record):
        return "%s (PID %s, started %s)" % (
            record.get("device", "an unknown device"),
            record.get("pid", "?"), record.get("started_at", "unknown"))

    def acquire(self, force=False):
        os.makedirs(self.library_root, exist_ok=True)
        current = self._current()
        if current and not force:
            raise LibraryLockError(
                "synced library is already writable on %s; close that app, wait for "
                "Syncthing to become Up to Date, or start this device with --read-only. "
                "Use --force-library-lock only after confirming the other writer is gone."
                % self._describe(current))
        for path in self.paths:
            atomic_json(path, self.record)
        if any((self._read(path) or {}).get("token") != self.token
               for path in self.paths):
            raise LibraryLockError("could not acquire the synced library writer lock")
        self.acquired = True
        return self

    def assert_owned(self):
        if not self.acquired:
            raise LibraryLockError("the synced library writer lock is not held")
        if any((self._read(path) or {}).get("token") != self.token
               for path in self.paths):
            self.acquired = False
            raise LibraryLockError(
                "the synced library writer lock changed; stop writing and resolve the "
                "Syncthing state before continuing")

    def release(self):
        if not self.acquired:
            return
        for path in self.paths:
            current = self._read(path)
            if current and current.get("token") == self.token:
                try:
                    os.remove(path)
                except FileNotFoundError:
                    pass
        self.acquired = False


def parse_multipart(content_type, body):
    if not content_type.lower().startswith("multipart/form-data"):
        raise ValueError("expected multipart/form-data")
    envelope = ("Content-Type: %s\r\nMIME-Version: 1.0\r\n\r\n" % content_type).encode()
    message = BytesParser(policy=policy.default).parsebytes(envelope + body)
    fields, files = {}, {}
    if not message.is_multipart():
        raise ValueError("invalid multipart upload")
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        payload = part.get_payload(decode=True) or b""
        filename = part.get_filename()
        if filename is None:
            fields[name] = payload.decode(part.get_content_charset() or "utf-8")
        else:
            files[name] = {"filename": os.path.basename(filename), "data": payload,
                           "content_type": part.get_content_type()}
    return fields, files


def progress_from_line(line, current=None):
    progress = dict(current or {"percent": 0, "stage": "Preparing alignment"})
    if "calibre normalize" in line:
        progress.update(percent=3, stage="Checking EPUB structure")
    elif "chapter pair(s)" in line:
        progress.update(percent=8, stage="Loading reviewed structure")
    elif "load LaBSE" in line:
        progress.update(percent=12, stage="Loading LaBSE and Bertalign")
    elif "embedding device:" in line:
        progress.update(percent=15, stage="Alignment model ready")
    else:
        match = re.search(r"── \[(\d+)/(\d+)\]", line)
        if match:
            chapter, total = int(match.group(1)), int(match.group(2))
            progress.update(percent=min(95, 15 + round(78 * (chapter - 1) / max(total, 1))),
                            stage="Aligning chapter %d of %d" % (chapter, total),
                            current=chapter, total=total)
        elif "wrote " in line and "chapter(s)" in line:
            progress.update(percent=100, stage="Reader is ready")
    return progress


class JobStore:
    def __init__(self, root, create=True):
        self.root = os.path.abspath(root)
        self._lock = threading.RLock()
        if create:
            os.makedirs(self.root, exist_ok=True)

    def directory(self, book_id):
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", book_id or ""):
            raise KeyError(book_id)
        return os.path.join(self.root, book_id)

    def path(self, book_id):
        return os.path.join(self.directory(book_id), "job.json")

    def get(self, book_id):
        with self._lock:
            path = self.path(book_id)
            if not os.path.isfile(path):
                raise KeyError(book_id)
            with open(path, encoding="utf-8") as f:
                return json.load(f)

    def save(self, state):
        with self._lock:
            state["updated_at"] = utc_now()
            atomic_json(self.path(state["id"]), state)
            return state

    def update(self, book_id, **changes):
        with self._lock:
            state = self.get(book_id)
            state.update(changes)
            return self.save(state)

    def list(self):
        states = []
        with self._lock:
            for path in Path(self.root).glob("*/job.json"):
                try:
                    with open(path, encoding="utf-8") as f:
                        states.append(json.load(f))
                except (OSError, ValueError):
                    continue
        return sorted(states, key=lambda item: item.get("created_at", ""), reverse=True)


class LocalLibrary:
    def __init__(self, job_root, data_dir, calibre=None, device=None,
                 ollama_model="qwen3.5:9b", read_only=False, writer_lock=None,
                 alignment_command=None, enable_refinement=False,
                 demo_job_root=PACKAGED_DEMO_JOB_ROOT, cloud=None,
                 cloud_cache_root=None, alignment_resolver=None,
                 alignment_backend_name="local", cloud_alignment=None):
        self.store = JobStore(job_root, create=not read_only)
        self.demo_store = (JobStore(demo_job_root, create=False)
                           if demo_job_root and os.path.isdir(demo_job_root) else None)
        self.data_dir = os.path.abspath(data_dir)
        if read_only:
            self.manifest_path = os.path.join(self.data_dir, emit.MANIFEST_NAME)
            if not os.path.isfile(self.manifest_path):
                raise ValueError("read-only library has no data/manifest.json")
        else:
            self.manifest_path = emit.ensure_manifest(self.data_dir)
        self.calibre = calibre
        self.device = device
        self.ollama_model = ollama_model
        self.alignment_command = list(alignment_command or [])
        self.alignment_resolver = alignment_resolver
        if alignment_backend_name not in alignment_backend.SUPPORTED_BACKENDS:
            raise ValueError("unsupported alignment backend")
        self.alignment_backend_name = alignment_backend_name
        self.cloud_alignment = cloud_alignment or alignment_backend.CloudAlignmentBackend()
        self._alignment_status_cache = None
        self.enable_refinement = bool(enable_refinement)
        self._threads = {}
        self._threads_lock = threading.Lock()
        self._alignment_lock = threading.Lock()
        self._processes = {}
        self._processes_lock = threading.Lock()
        self._reader_cache = {}
        self._reader_cache_lock = threading.Lock()
        self._reviews_lock = threading.RLock()
        self._corrections_lock = threading.RLock()
        self.read_only = read_only
        self.writer_lock = writer_lock
        self.cloud = cloud
        self._cloud_user_cache = {}
        self._cloud_user_cache_lock = threading.Lock()
        self.content_packages = cloud_library.ContentPackage(
            self.store.root, self.data_dir,
            cloud_cache_root or os.path.join(self.store.root, ".cloud-cache"))
        if not self.read_only:
            self._recover_interrupted_jobs()

    def require_writable(self):
        if self.read_only:
            raise LibraryReadOnlyError(
                "this device opened the synced library in read-only mode")
        if self.writer_lock:
            self.writer_lock.assert_owned()

    def alignment_status(self, refresh=False):
        """Return runnable Engine/model state and optionally rescan install paths."""
        if self.alignment_backend_name == "cloud":
            status = self.cloud_alignment.status()
            return {
                **status,
                "refinement": self.enable_refinement,
                "supported_backends": list(alignment_backend.SUPPORTED_BACKENDS),
            }
        if refresh and self.alignment_resolver:
            self.alignment_command = list(self.alignment_resolver() or [])
            self._alignment_status_cache = None
        if self._alignment_status_cache is not None:
            return dict(self._alignment_status_cache)
        if not self.alignment_command:
            status = {
                "available": False,
                "refinement": self.enable_refinement,
                "reason": "engine_not_installed",
                "provider": "local",
                "execution": "local",
            }
        else:
            try:
                capabilities = alignment_engine_capabilities(self.alignment_command)
                status = {
                    "available": True,
                    "refinement": self.enable_refinement,
                    "reason": None,
                    "provider": "local",
                    "execution": "local",
                    **capabilities,
                }
            except (OSError, subprocess.SubprocessError, ValueError,
                    json.JSONDecodeError) as exc:
                status = {
                    "available": False,
                    "refinement": self.enable_refinement,
                    "reason": "engine_probe_failed",
                    "provider": "local",
                    "execution": "local",
                    "error": str(exc),
                }
        status["supported_backends"] = list(alignment_backend.SUPPORTED_BACKENDS)
        self._alignment_status_cache = dict(status)
        return status

    def _recover_interrupted_jobs(self):
        for state in self.store.list():
            if state.get("status") == "importing":
                paths = self._paths(state)
                ready = all(os.path.isfile(paths[key]) for key in
                            ("en_structure", "zh_structure", "profile"))
                if ready:
                    self.store.update(state["id"], status="awaiting_structure_review",
                                      progress={"percent": 100, "stage": "Structure ready for review"})
                else:
                    self.store.update(state["id"], status="failed",
                                      progress={"percent": 100, "stage": "Import was interrupted"},
                                      error="The app stopped during EPUB import. Import the book again.")
            elif state.get("status") in {"queued", "aligning"}:
                self.store.update(state["id"], status="failed",
                                  progress={"percent": 100, "stage": "Alignment was interrupted"},
                                  error="The app stopped during alignment. It is safe to retry.")

    def _paths(self, state, store=None):
        store = store or self.store
        job_dir = store.directory(state["id"])
        work_root = os.path.join(job_dir, "pipeline")
        pipeline_job = os.path.join(work_root, state["id"])
        return {
            "job": job_dir,
            "uploads": os.path.join(job_dir, "uploads"),
            "work_root": work_root,
            "pipeline_job": pipeline_job,
            "en_structure": os.path.join(pipeline_job, "en", "structure.json"),
            "zh_structure": os.path.join(pipeline_job, "zh", "structure.json"),
            "en_oeb": os.path.join(pipeline_job, "en", "oeb"),
            "zh_oeb": os.path.join(pipeline_job, "zh", "oeb"),
            "profile": os.path.join(pipeline_job, "structure-profile.json"),
            "report": os.path.join(pipeline_job, "report.json"),
        }

    def _reader_state(self, book_id):
        try:
            return self.store.get(book_id), self.store
        except KeyError:
            if self.demo_store is None:
                raise
            return self.demo_store.get(book_id), self.demo_store

    @staticmethod
    def _public(state):
        result = dict(state)
        result.pop("paths", None)
        result["reader_url"] = "/reader?book=" + state["id"] if state["status"] == "ready" else None
        return result

    def list_books(self):
        jobs = [self._public(state) for state in self.store.list()]
        known = {state["id"] for state in jobs}
        if os.path.isfile(self.manifest_path):
            try:
                with open(self.manifest_path, encoding="utf-8-sig") as f:
                    manifest = json.load(f)
                for book in manifest.get("books", []):
                    if book.get("id") not in known:
                        jobs.append({"id": book.get("id"), "title": book.get("title"),
                                     "status": "ready", "existing": True,
                                     "reader_url": "/reader?book=" + book.get("id", "")})
            except (OSError, ValueError):
                pass
        return jobs

    @property
    def cloud_enabled(self):
        return self.cloud is not None

    def _cloud_required(self):
        if not self.cloud:
            raise cloud_library.CloudLibraryError(
                "cloud library is not configured on this installation")
        return self.cloud

    def cloud_books(self, token):
        return self._cloud_required().books(token)

    def cloud_user(self, token):
        cache_key = hashlib.sha256(token.encode("utf-8")).hexdigest()
        now = time.monotonic()
        with self._cloud_user_cache_lock:
            cached = self._cloud_user_cache.get(cache_key)
            if cached and now - cached[0] < 30:
                return cached[1]
        user = self._cloud_required().user(token)
        with self._cloud_user_cache_lock:
            if len(self._cloud_user_cache) >= 32:
                oldest = min(self._cloud_user_cache,
                             key=lambda key: self._cloud_user_cache[key][0])
                self._cloud_user_cache.pop(oldest, None)
            self._cloud_user_cache[cache_key] = (now, user)
        return user

    def _invalidate_cloud_user(self, token):
        cache_key = hashlib.sha256(token.encode("utf-8")).hexdigest()
        with self._cloud_user_cache_lock:
            self._cloud_user_cache.pop(cache_key, None)

    def cloud_account(self, token):
        user = self.cloud_user(token)
        identities = []
        for identity in user.get("identities") or []:
            data = identity.get("identity_data") or {}
            identities.append({
                "id": identity.get("identity_id") or identity.get("id"),
                "provider": identity.get("provider"),
                "email": data.get("email"),
                "created_at": identity.get("created_at"),
                "last_sign_in_at": identity.get("last_sign_in_at"),
            })
        return {
            "id": user.get("id"),
            "email": user.get("email"),
            "created_at": user.get("created_at"),
            "last_sign_in_at": user.get("last_sign_in_at"),
            "password_enabled": self._cloud_required().has_password(token),
            "identities": identities,
        }

    def update_cloud_password(self, token, password, nonce=None, current_password=None):
        self._cloud_required().update_password(
            token, password, nonce=nonce, current_password=current_password)
        self._invalidate_cloud_user(token)
        return self.cloud_account(token)

    def unlink_cloud_identity(self, token, identity_id):
        user = self.cloud_user(token)
        identities = user.get("identities") or []
        identity = next((item for item in identities if
                         (item.get("identity_id") or item.get("id")) == identity_id), None)
        if identity is None:
            raise cloud_library.CloudLibraryError(
                "sign-in connection was not found", "identity_not_found")
        if len(identities) < 2:
            raise cloud_library.CloudLibraryError(
                "connect another provider before removing this sign-in method",
                "single_identity_not_deletable")
        self._cloud_required().unlink_identity(token, identity_id)
        self._invalidate_cloud_user(token)
        return self.cloud_account(token)

    def publish_cloud_book(self, book_id, token):
        self.require_writable()
        state = self.store.get(book_id)
        package = self.content_packages.build(state, self._manifest_book(book_id))
        client = self._cloud_required()
        record = client.publish(token, package)
        corrections = self.alignment_corrections(book_id)
        if corrections.get("entries") or corrections.get("updated_at"):
            client.save_state(
                token, book_id, "alignment-corrections",
                self._cloud_alignment_correction_value(corrections), "publisher")
        reviews = self.alignment_reviews(book_id)
        if any(item.get("decision") in {"confirmed", "flagged"}
               for item in reviews.get("items", [])):
            client.save_state(
                token, book_id, "alignment-reviews",
                self._cloud_alignment_review_value(reviews), "publisher")
        self.store.update(book_id, cloud={
            "version": record["current_version"],
            "object_path": record["object_path"],
            "size_bytes": record["size_bytes"],
            "downloaded": False,
        })
        return {"book": record, "local": self.detail(book_id)}

    def _install_manifest_book(self, manifest_book):
        with open(self.manifest_path, encoding="utf-8-sig") as handle:
            manifest = json.load(handle)
        books = manifest.setdefault("books", [])
        for index, item in enumerate(books):
            if item.get("id") == manifest_book.get("id"):
                books[index] = manifest_book
                break
        else:
            books.append(manifest_book)
        atomic_json(self.manifest_path, manifest)

    def download_cloud_book(self, book_id, token):
        self.require_writable()
        client = self._cloud_required()
        record = client.book(token, book_id)
        version = record["current_version"]
        destination = os.path.join(
            self.content_packages.cache_root, "downloads", version + ".pebook")
        if not os.path.isfile(destination):
            client.download(token, record, destination)
        metadata = self.content_packages.install(destination, version, atomic_json)
        self._install_manifest_book(metadata["manifest_book"])
        state = self.store.get(book_id)
        cloud = dict(state.get("cloud", {}), version=version,
                     object_path=record["object_path"],
                     size_bytes=record["size_bytes"], downloaded=True)
        self.store.update(book_id, cloud=cloud)
        with self._reader_cache_lock:
            self._reader_cache.pop(book_id, None)
        return self.detail(book_id)

    def remove_cloud_download(self, book_id):
        self.require_writable()
        state = self.store.get(book_id)
        cloud = state.get("cloud", {})
        if not cloud.get("downloaded"):
            raise ValueError("this book was created locally and cannot be removed as a download")
        job_dir = os.path.abspath(self.store.directory(book_id))
        data_dir = os.path.abspath(os.path.join(self.data_dir, book_id))
        if os.path.commonpath([job_dir, self.store.root]) != self.store.root:
            raise ValueError("invalid downloaded job directory")
        if os.path.commonpath([data_dir, self.data_dir]) != self.data_dir:
            raise ValueError("invalid downloaded reader directory")
        with open(self.manifest_path, encoding="utf-8-sig") as handle:
            manifest = json.load(handle)
        manifest["books"] = [item for item in manifest.get("books", [])
                             if item.get("id") != book_id]
        atomic_json(self.manifest_path, manifest)
        shutil.rmtree(job_dir)
        shutil.rmtree(data_dir, ignore_errors=True)
        version = cloud.get("version")
        if version and re.fullmatch(r"[a-f0-9]{64}", version):
            try:
                os.remove(os.path.join(
                    self.content_packages.cache_root, "downloads", version + ".pebook"))
            except FileNotFoundError:
                pass
        with self._reader_cache_lock:
            self._reader_cache.pop(book_id, None)
        return {"removed_download": book_id}

    def cloud_reader_state(self, book_id, token):
        return self._cloud_required().state(token, book_id)

    def save_cloud_reader_state(self, book_id, token, state_key, value, device_id):
        return self._cloud_required().save_state(
            token, book_id, state_key, value, device_id)

    def create_book(self, title, source_language, translation_language,
                    source_file, translation_file):
        self.require_writable()
        title = " ".join((title or "").split()).strip()
        if not title or len(title) > 200:
            raise ValueError("book title is required and must be under 200 characters")
        if (source_language, translation_language) != SUPPORTED_PAIR:
            raise ValueError("this version currently supports English original → Chinese translation")
        for label, upload in (("original", source_file), ("translation", translation_file)):
            if not upload or not upload.get("data"):
                raise ValueError("%s EPUB is required" % label)
            if not upload.get("filename", "").lower().endswith(".epub"):
                raise ValueError("%s file must use the .epub extension" % label)
            if not zipfile.is_zipfile(io.BytesIO(upload["data"])):
                raise ValueError("%s file is not a valid EPUB/ZIP container" % label)

        book_id = "%s-%s" % (slug(title), uuid.uuid4().hex[:8])
        job_dir = self.store.directory(book_id)
        upload_dir = os.path.join(job_dir, "uploads")
        os.makedirs(upload_dir, exist_ok=False)
        source_path = os.path.join(upload_dir, "original.epub")
        translation_path = os.path.join(upload_dir, "translation.epub")
        with open(source_path, "wb") as f:
            f.write(source_file["data"])
        with open(translation_path, "wb") as f:
            f.write(translation_file["data"])
        now = utc_now()
        state = {
            "schema_version": JOB_SCHEMA_VERSION,
            "id": book_id,
            "title": title,
            "source_language": source_language,
            "translation_language": translation_language,
            "source_filename": source_file["filename"],
            "translation_filename": translation_file["filename"],
            "status": "importing",
            "progress": {"percent": 2, "stage": "Saving uploaded EPUBs"},
            "created_at": now,
            "updated_at": now,
            "log": [],
            "paths": {"source": source_path, "translation": translation_path},
        }
        self.store.save(state)
        self._start_thread(book_id, self._ingest_job)
        return self._public(state)

    def cancel_job(self, book_id):
        self.require_writable()
        state = self.store.get(book_id)
        if state.get("status") not in {
                "awaiting_structure_review", "structure_confirmed", "blocked", "failed"}:
            raise ValueError("only an unfinished, inactive job can be cancelled")

        with self._threads_lock:
            thread = self._threads.get(book_id)
            if thread and thread.is_alive():
                raise ValueError("wait for the current job activity to finish before cancelling")
            self._threads.pop(book_id, None)

        job_dir = os.path.abspath(self.store.directory(book_id))
        if os.path.commonpath([job_dir, self.store.root]) != self.store.root:
            raise ValueError("invalid job directory")
        shutil.rmtree(job_dir)
        return {"cancelled": book_id}

    def _start_thread(self, book_id, target):
        with self._threads_lock:
            current = self._threads.get(book_id)
            if current and current.is_alive():
                raise ValueError("a job is already running for this book")
            thread = threading.Thread(target=target, args=(book_id,), daemon=True,
                                      name="book-" + book_id)
            self._threads[book_id] = thread
            thread.start()

    def _ingest_job(self, book_id):
        try:
            state = self.store.update(book_id, progress={"percent": 4, "stage": "Normalizing original EPUB"})
            paths = self._paths(state)
            en = ingest.ingest_epub(state["paths"]["source"],
                                    os.path.join(paths["pipeline_job"], "en"),
                                    "en", self.calibre)
            self.store.update(book_id, progress={"percent": 45, "stage": "Normalizing translation EPUB"})
            zh = ingest.ingest_epub(state["paths"]["translation"],
                                    os.path.join(paths["pipeline_job"], "zh"),
                                    "zh", self.calibre)
            self.store.update(book_id, progress={"percent": 82, "stage": "Inferring chapter structure"})
            profile = pairing.build_profile(en, zh)
            pairing.write_profile(paths["profile"], profile)
            self.store.update(
                book_id, status="awaiting_structure_review",
                progress={"percent": 100, "stage": "Structure ready for review"},
                structure={"en_sections": len(en["sections"]),
                           "zh_sections": len(zh["sections"]),
                           "suggested_pairs": len(profile["pairs"])})
        except Exception as exc:
            self.store.update(book_id, status="failed",
                              progress={"percent": 100, "stage": "Import failed"},
                              error=str(exc))

    def _load_structures(self, state, paths=None):
        paths = paths or self._paths(state)
        with open(paths["en_structure"], encoding="utf-8") as f:
            en = json.load(f)
        with open(paths["zh_structure"], encoding="utf-8") as f:
            zh = json.load(f)
        return en, zh, paths

    def _manifest_book(self, book_id):
        with open(self.manifest_path, encoding="utf-8-sig") as f:
            manifest = json.load(f)
        return next((book for book in manifest.get("books", [])
                     if book.get("id") == book_id), None)

    @staticmethod
    def _ignored_status(profile, side, section_id):
        ignored = profile.get("diagnostics", {}).get("ignored", {}).get(side, {})
        labels = {
            "excluded": "excluded",
            "no_counterpart": "no-counterpart",
            "outside_body_range": "outside-body",
        }
        for key, label in labels.items():
            if section_id in ignored.get(key, []):
                return label
        return "unmapped"

    def _build_publication(self, state, structures, profile, manifest_book):
        lookups = {side: {section["id"]: section
                          for section in structures[side].get("sections", [])}
                   for side in ("en", "zh")}
        represented_hrefs = {
            side: {href for section in structures[side].get("sections", [])
                   for href in (section.get("source_hrefs") or [section.get("href")])
                   if href}
            for side in ("en", "zh")
        }
        pair_by_section = {"en": {}, "zh": {}}
        for pair in profile.get("pairs", []):
            for side in ("en", "zh"):
                for section_id in pair.get(side, []):
                    pair_by_section[side][section_id] = pair

        chapter_files = {chapter.get("id"): chapter.get("file")
                         for chapter in (manifest_book or {}).get("chapters", [])}
        entries, emitted_pairs = [], set()
        for section in structures["en"].get("sections", []):
            pair = pair_by_section["en"].get(section["id"])
            if pair:
                if pair["id"] in emitted_pairs:
                    continue
                emitted_pairs.add(pair["id"])
                en_titles = [lookups["en"][item]["title"] for item in pair["en"]]
                zh_titles = [lookups["zh"][item]["title"] for item in pair["zh"]]
                entries.append({
                    "id": "pair/" + pair["id"], "pair_id": pair["id"],
                    "kind": "pair", "status": "aligned",
                    "title": " / ".join(en_titles) + " · " + " / ".join(zh_titles),
                    "sections": {"en": pair["en"], "zh": pair["zh"]},
                    "data_file": chapter_files.get(pair["id"]),
                })
            else:
                entries.append({
                    "id": "en/" + section["id"], "kind": "single",
                    "status": self._ignored_status(profile, "en", section["id"]),
                    "title": section["title"],
                    "sections": {"en": [section["id"]], "zh": []},
                })

        # Translation-only matter is still part of the publication. Append it
        # after the source timeline so it can never disappear from the reader.
        for section in structures["zh"].get("sections", []):
            if section["id"] in pair_by_section["zh"]:
                continue
            entries.append({
                "id": "zh/" + section["id"], "kind": "single",
                "status": self._ignored_status(profile, "zh", section["id"]),
                "title": section["title"],
                "sections": {"en": [], "zh": [section["id"]]},
            })

        # A valid spine item can contain only an image or other fixed-layout
        # content, so text extraction may not have created a section for it.
        # Keep those documents navigable too: alignment coverage must never be
        # mistaken for publication coverage.
        for side in ("en", "zh"):
            for index, href in enumerate(structures[side].get("spine", []), 1):
                if href in represented_hrefs[side]:
                    continue
                entries.append({
                    "id": "%s/spine-document-%04d" % (side, index),
                    "kind": "spine-document", "status": "unmapped",
                    "title": Path(href).stem.replace("_", " "),
                    "sections": {"en": [], "zh": []},
                    "documents": {"en": [href] if side == "en" else [],
                                  "zh": [href] if side == "zh" else []},
                })

        status_counts = {}
        for entry in entries:
            status_counts[entry["status"]] = status_counts.get(entry["status"], 0) + 1
        return {
            "schema_version": 1,
            "book": {"id": state["id"], "title": state["title"]},
            "labels": {
                "en": (manifest_book or {}).get("left", {}).get("label", "English"),
                "zh": (manifest_book or {}).get("right", {}).get("label", "Chinese"),
            },
            "entries": entries,
            "coverage": {
                "entries": len(entries), "statuses": status_counts,
                "spine": {side: len(structures[side].get("spine", []))
                          for side in ("en", "zh")},
                "text_sections": {side: len(structures[side].get("sections", []))
                                  for side in ("en", "zh")},
            },
        }

    def _reader_context(self, book_id):
        state, store = self._reader_state(book_id)
        paths = self._paths(state, store)
        required = [paths["en_structure"], paths["zh_structure"], paths["profile"],
                    self.manifest_path]
        if not all(os.path.isfile(path) for path in required):
            raise ValueError("full EPUB artifacts are unavailable for this book")
        stamp = tuple(os.path.getmtime(path) for path in required)
        with self._reader_cache_lock:
            cached = self._reader_cache.get(book_id)
            if cached and cached["stamp"] == stamp:
                return cached
        en, zh, _ = self._load_structures(state, paths)
        with open(paths["profile"], encoding="utf-8") as f:
            profile = json.load(f)
        manifest_book = self._manifest_book(book_id)
        publication = self._build_publication(
            state, {"en": en, "zh": zh}, profile, manifest_book)
        context = {"stamp": stamp, "state": state, "paths": paths,
                   "structures": {"en": en, "zh": zh}, "profile": profile,
                   "manifest_book": manifest_book, "publication": publication}
        with self._reader_cache_lock:
            self._reader_cache[book_id] = context
        return context

    def publication(self, book_id):
        return self._reader_context(book_id)["publication"]

    @staticmethod
    def _annotate_blocks(blocks, beads, side, other):
        actual = "".join(bead.get(side, "") for bead in beads)
        expected = "".join(("" if index == 0 else "\n\n") + block["text"]
                           for index, block in enumerate(blocks))
        complete = actual == expected
        bead_ranges, cursor = [], 0
        for bead in beads:
            text = bead.get(side, "")
            start, cursor = cursor, cursor + len(text)
            if text:
                bead_ranges.append((start, cursor, bead))

        output, cursor = [], 0
        for index, block in enumerate(blocks):
            if index:
                cursor += 2
            start, end = cursor, cursor + len(block["text"])
            overlaps = [bead for bead_start, bead_end, bead in bead_ranges
                        if bead_start < end and bead_end > start]
            cursor = end
            state = "untracked"
            if overlaps:
                if any(not bead.get(other, "") for bead in overlaps):
                    state = "gap"
                elif any(bead.get("conf") == "loose" for bead in overlaps):
                    state = "loose"
                else:
                    state = "aligned"
            item = dict(block)
            overlap_scores = [bead.get("score") for bead in overlaps
                              if isinstance(bead.get("score"), (int, float))]
            ranges = []
            for bead_start, bead_end, bead in (bead_ranges if complete else []):
                if bead_start >= end or bead_end <= start:
                    continue
                if not bead.get(other, ""):
                    bead_state = "gap"
                elif bead.get("conf") == "loose":
                    bead_state = "loose"
                else:
                    bead_state = "aligned"
                ranges.append({
                    "bead": bead.get("id"),
                    "start": max(bead_start, start) - start,
                    "end": min(bead_end, end) - start,
                    "state": bead_state,
                    "score": bead.get("score"),
                })
            item["alignment"] = {
                "state": state,
                "beads": [bead.get("id") for bead in overlaps],
                "score": min(overlap_scores, default=None),
                "ranges": ranges,
            }
            output.append(item)
        return output, complete

    def _alignment_correction_path(self, book_id):
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", book_id or ""):
            raise KeyError(book_id)
        return os.path.join(self.store.root, ".alignment-corrections", book_id + ".json")

    def _load_alignment_correction_ledger(self, book_id):
        path = self._alignment_correction_path(book_id)
        if not os.path.isfile(path):
            return {"schema_version": 1, "book_id": book_id, "entries": {}}
        with open(path, encoding="utf-8") as handle:
            ledger = json.load(handle)
        if ledger.get("book_id") != book_id or not isinstance(ledger.get("entries"), dict):
            raise ValueError("invalid alignment correction ledger")
        return ledger

    @staticmethod
    def _validated_cloud_timestamp(value):
        if not isinstance(value, str) or len(value) > 80:
            raise ValueError("cloud alignment correction timestamp is invalid")
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("cloud alignment correction timestamp is invalid") from exc
        if parsed.tzinfo is None:
            raise ValueError("cloud alignment correction timestamp must include a timezone")
        return value

    def alignment_corrections(self, book_id):
        """Return a portable snapshot without exposing local paths or generated files."""
        with self._corrections_lock:
            ledger = self._load_alignment_correction_ledger(book_id)
            entries = []
            for relative, correction in ledger["entries"].items():
                entry_id = correction.get("entry_id")
                if not isinstance(entry_id, str) or not entry_id:
                    continue
                try:
                    current_relative, document = self._alignment_source(book_id, entry_id)
                except (KeyError, OSError, ValueError):
                    continue
                baseline = document.get("beads", [])
                if (current_relative != relative
                        or correction.get("baseline_fingerprint")
                        != self._beads_fingerprint(baseline)
                        or not isinstance(correction.get("beads"), list)):
                    continue
                beads = [{"en": bead.get("en", ""), "zh": bead.get("zh", "")}
                         for bead in correction["beads"]]
                try:
                    self._validated_correction_beads(baseline, baseline, beads)
                except ValueError:
                    continue
                entries.append({
                    "entry_id": entry_id,
                    "baseline_fingerprint": correction["baseline_fingerprint"],
                    "beads": beads,
                    "updated_at": correction.get("updated_at"),
                })
        entries.sort(key=lambda item: item["entry_id"])
        return {"schema_version": 1, "book_id": book_id,
                "updated_at": ledger.get("updated_at"), "entries": entries}

    @staticmethod
    def _cloud_alignment_correction_value(corrections):
        return {
            "schema_version": 1,
            "updated_at": corrections.get("updated_at"),
            "entries": [{
                "entry_id": item["entry_id"],
                "baseline_fingerprint": item["baseline_fingerprint"],
                "beads": [{"en": bead["en"], "zh": bead["zh"]}
                          for bead in item.get("beads", [])],
                "updated_at": item.get("updated_at"),
            } for item in corrections.get("entries", [])],
        }

    def replace_alignment_corrections(self, book_id, snapshot, cloud_updated_at,
                                      expected_local_updated_at=None,
                                      check_local_version=False):
        """Atomically install a newer cloud snapshot after validating every entry."""
        self.require_writable()
        if not isinstance(snapshot, dict) or snapshot.get("schema_version") != 1:
            raise ValueError("unsupported cloud alignment correction schema")
        proposed_entries = snapshot.get("entries")
        if not isinstance(proposed_entries, list) or len(proposed_entries) > 5000:
            raise ValueError("cloud alignment corrections must be a bounded list")
        applied_at = self._validated_cloud_timestamp(cloud_updated_at)
        replacements, seen = {}, set()
        for item in proposed_entries:
            if not isinstance(item, dict):
                raise ValueError("each cloud alignment correction must be an object")
            entry_id = item.get("entry_id")
            if not isinstance(entry_id, str) or not entry_id or entry_id in seen:
                raise ValueError("cloud alignment correction entry ids must be unique")
            seen.add(entry_id)
            relative, document = self._alignment_source(book_id, entry_id)
            baseline = document.get("beads", [])
            baseline_fingerprint = self._beads_fingerprint(baseline)
            if item.get("baseline_fingerprint") != baseline_fingerprint:
                raise ValueError(
                    "cloud alignment correction does not match this publication version")
            beads = self._validated_correction_beads(
                baseline, baseline, item.get("beads"))
            if relative in replacements:
                raise ValueError(
                    "cloud alignment corrections target the same section more than once")
            replacements[relative] = {
                "entry_id": entry_id,
                "baseline_fingerprint": baseline_fingerprint,
                "beads": beads,
                "updated_at": applied_at,
            }
        with self._corrections_lock:
            current = self._load_alignment_correction_ledger(book_id)
            if (check_local_version
                    and current.get("updated_at") != expected_local_updated_at):
                raise ValueError(
                    "alignment changed while cloud corrections were being restored")
            atomic_json(self._alignment_correction_path(book_id), {
                "schema_version": 1,
                "book_id": book_id,
                "entries": replacements,
                "updated_at": applied_at,
            })
        return self.alignment_corrections(book_id)

    @staticmethod
    def _beads_fingerprint(beads):
        content = [{"id": bead.get("id"), "en": bead.get("en", ""),
                    "zh": bead.get("zh", "")}
                   for bead in beads]
        encoded = json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def _effective_beads(self, book_id, relative, baseline):
        with self._corrections_lock:
            ledger = self._load_alignment_correction_ledger(book_id)
            correction = ledger["entries"].get(relative)
        baseline_fingerprint = self._beads_fingerprint(baseline)
        if (correction and correction.get("baseline_fingerprint") == baseline_fingerprint
                and isinstance(correction.get("beads"), list)):
            return [dict(bead) for bead in correction["beads"]], True
        return [dict(bead) for bead in baseline], False

    def _alignment_source(self, book_id, entry_id):
        manifest_book = self._manifest_book(book_id)
        if manifest_book is None:
            raise KeyError(book_id)
        relative = None
        for chapter in manifest_book.get("chapters", []):
            if chapter.get("id") == entry_id:
                relative = chapter.get("file")
                break
        if relative is None:
            try:
                publication = self._reader_context(book_id)["publication"]
                entry = next((item for item in publication["entries"]
                              if item.get("id") == entry_id), None)
                relative = None if entry is None else entry.get("data_file")
            except (KeyError, OSError, ValueError):
                relative = None
        if not relative:
            raise ValueError("this publication entry has no editable alignment")
        path = os.path.abspath(os.path.join(self.data_dir, relative))
        if os.path.commonpath([path, self.data_dir]) != self.data_dir:
            raise ValueError("invalid reader data path")
        with open(path, encoding="utf-8") as handle:
            document = json.load(handle)
        if not isinstance(document.get("beads"), list):
            raise ValueError("alignment document has no beads")
        return relative, document

    def alignment_document(self, book_id, entry_id):
        relative, document = self._alignment_source(book_id, entry_id)
        baseline = document.get("beads", [])
        beads, corrected = self._effective_beads(book_id, relative, baseline)
        return {
            "schema_version": 1,
            "book_id": book_id,
            "entry_id": entry_id,
            "data_file": relative,
            "meta": document.get("meta", {}),
            "baseline_fingerprint": self._beads_fingerprint(baseline),
            "effective_fingerprint": self._beads_fingerprint(beads),
            "corrected": corrected,
            "can_edit": not self.read_only,
            "beads": beads,
        }

    @staticmethod
    def _validated_correction_beads(baseline, current, proposed):
        if not isinstance(proposed, list) or not proposed:
            raise ValueError("a correction must contain at least one alignment group")
        if len(proposed) > 20000:
            raise ValueError("alignment correction contains too many groups")
        cleaned = []
        for item in proposed:
            if not isinstance(item, dict):
                raise ValueError("each alignment group must be an object")
            en, zh = item.get("en", ""), item.get("zh", "")
            if not isinstance(en, str) or not isinstance(zh, str):
                raise ValueError("alignment text must be a string")
            if not en.strip() and not zh.strip():
                raise ValueError("an alignment group cannot be empty on both sides")
            cleaned.append({"en": en, "zh": zh})
        for side in ("en", "zh"):
            expected = "".join(bead.get(side, "") for bead in baseline)
            actual = "".join(bead[side] for bead in cleaned)
            if actual != expected:
                raise ValueError(
                    "%s correction must preserve every character in its original order" % side)

        reusable = {}
        for bead in current:
            reusable.setdefault((bead.get("en", ""), bead.get("zh", "")), []).append(bead)
        output, used_ids = [], set()
        for index, item in enumerate(cleaned):
            key = (item["en"], item["zh"])
            candidates = reusable.get(key, [])
            original = next((candidate for candidate in candidates
                             if candidate.get("id") not in used_ids), None)
            if original is not None:
                record = dict(original)
            else:
                digest = hashlib.sha256((item["en"] + "\0" + item["zh"] +
                                         "\0" + str(index)).encode("utf-8")).hexdigest()[:12]
                record = {"id": "m-" + digest, "conf": "manual", "score": None,
                          "en": item["en"], "zh": item["zh"], "manual": True}
            while record.get("id") in used_ids:
                record["id"] = record.get("id", "m") + "-" + str(index)
            used_ids.add(record.get("id"))
            output.append(record)
        return output

    def save_alignment_correction(self, book_id, entry_id, proposed,
                                  effective_fingerprint=None, reset=False):
        self.require_writable()
        relative, document = self._alignment_source(book_id, entry_id)
        baseline = document.get("beads", [])
        with self._corrections_lock:
            ledger = self._load_alignment_correction_ledger(book_id)
            current, _ = self._effective_beads(book_id, relative, baseline)
            if effective_fingerprint and effective_fingerprint != self._beads_fingerprint(current):
                raise ValueError("alignment changed while it was being edited; reopen the editor")
            if reset:
                ledger["entries"].pop(relative, None)
            else:
                beads = self._validated_correction_beads(baseline, current, proposed)
                ledger["entries"][relative] = {
                    "entry_id": entry_id,
                    "baseline_fingerprint": self._beads_fingerprint(baseline),
                    "beads": beads,
                    "updated_at": utc_now(),
                }
            ledger["updated_at"] = utc_now()
            atomic_json(self._alignment_correction_path(book_id), ledger)
        return self.alignment_document(book_id, entry_id)

    def preview_alignment_correction(self, book_id, entry_id, proposed,
                                     effective_fingerprint=None):
        relative, document = self._alignment_source(book_id, entry_id)
        baseline = document.get("beads", [])
        current, _ = self._effective_beads(book_id, relative, baseline)
        if (effective_fingerprint
                and effective_fingerprint != self._beads_fingerprint(current)):
            raise ValueError("alignment changed while it was being edited; reopen the editor")
        beads = self._validated_correction_beads(baseline, current, proposed)
        return self.publication_entry(book_id, entry_id, preview_beads=beads)

    def publication_entry(self, book_id, entry_id, preview_beads=None):
        context = self._reader_context(book_id)
        entry = next((item for item in context["publication"]["entries"]
                      if item["id"] == entry_id), None)
        if entry is None:
            raise KeyError(entry_id)
        beads = []
        baseline_fingerprint = None
        effective_fingerprint = None
        corrected = False
        if entry.get("data_file"):
            data_path = os.path.abspath(os.path.join(self.data_dir, entry["data_file"]))
            if os.path.commonpath([data_path, self.data_dir]) != self.data_dir:
                raise ValueError("invalid reader data path")
            with open(data_path, encoding="utf-8") as f:
                baseline = json.load(f).get("beads", [])
            baseline_fingerprint = self._beads_fingerprint(baseline)
            if preview_beads is None:
                beads, corrected = self._effective_beads(
                    book_id, entry["data_file"], baseline)
            else:
                beads, corrected = [dict(bead) for bead in preview_beads], True
            effective_fingerprint = self._beads_fingerprint(beads)

        sides = {}
        for side, other in (("en", "zh"), ("zh", "en")):
            lookup = {section["id"]: section
                      for section in context["structures"][side].get("sections", [])}
            selected = [lookup[section_id] for section_id in entry["sections"][side]]
            documents = list(entry.get("documents", {}).get(side, []))
            seen, blocks = set(documents), []
            for section in selected:
                hrefs = section.get("source_hrefs") or [section.get("href")]
                hrefs = [href for href in hrefs if href]
                for href in hrefs:
                    if href not in seen:
                        seen.add(href)
                        documents.append(href)
                for block in section.get("blocks", []):
                    item = dict(block, section_id=section["id"],
                                candidate_hrefs=hrefs)
                    blocks.append(item)
            if beads:
                blocks, complete = self._annotate_blocks(blocks, beads, side, other)
            else:
                complete = True
                for block in blocks:
                    block["alignment"] = {"state": entry["status"],
                                          "beads": [], "score": None}
            sides[side] = {
                "documents": documents,
                "sections": [{"id": section["id"], "title": section["title"],
                              "fragment": section.get("fragment", "")}
                             for section in selected],
                "blocks": blocks,
                "mapping_complete": complete,
            }
        bead_summary = [{"id": bead.get("id"), "conf": bead.get("conf"),
                         "score": bead.get("score"), "en": bead.get("en", ""),
                         "zh": bead.get("zh", ""), "manual": bool(bead.get("manual")),
                         "kind": "gap" if not bead.get("en") or not bead.get("zh") else "link"}
                        for bead in beads]
        return {"entry": entry, "sides": sides, "beads": bead_summary,
                "baseline_fingerprint": baseline_fingerprint,
                "effective_fingerprint": effective_fingerprint,
                "corrected": corrected, "can_edit": bool(beads) and not self.read_only}

    def _alignment_review_path(self, book_id):
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", book_id or ""):
            raise KeyError(book_id)
        return os.path.join(self.store.root, ".alignment-reviews", book_id + ".json")

    def _load_alignment_review_ledger(self, book_id):
        path = self._alignment_review_path(book_id)
        if not os.path.isfile(path):
            return {"schema_version": 1, "book_id": book_id, "reviews": {}}
        with open(path, encoding="utf-8") as f:
            ledger = json.load(f)
        if ledger.get("book_id") != book_id or not isinstance(ledger.get("reviews"), dict):
            raise ValueError("invalid alignment review ledger")
        return ledger

    @staticmethod
    def _bead_fingerprint(bead):
        content = (str(bead.get("en", "")) + "\0" + str(bead.get("zh", ""))).encode("utf-8")
        return hashlib.sha256(content).hexdigest()

    def _alignment_review_candidates(self, book_id, ledger):
        manifest_book = self._manifest_book(book_id)
        if manifest_book is None:
            raise KeyError(book_id)

        # Full-publication entry ids differ from legacy manifest chapter ids.
        # Resolve through the shared data file when OEB work artifacts exist.
        entry_by_file, has_full_publication = {}, False
        try:
            publication_entries = self._reader_context(book_id)["publication"]["entries"]
            has_full_publication = True
            for entry in publication_entries:
                if entry.get("data_file"):
                    entry_by_file[entry["data_file"]] = entry["id"]
        except (KeyError, OSError, ValueError):
            pass

        output = []
        for chapter in manifest_book.get("chapters", []):
            relative = chapter.get("file")
            if not relative:
                continue
            data_path = os.path.abspath(os.path.join(self.data_dir, relative))
            if os.path.commonpath([data_path, self.data_dir]) != self.data_dir:
                raise ValueError("invalid reader data path")
            try:
                with open(data_path, encoding="utf-8") as f:
                    baseline = json.load(f).get("beads", [])
            except FileNotFoundError:
                continue
            beads, _ = self._effective_beads(book_id, relative, baseline)
            entry_id = entry_by_file.get(relative) if has_full_publication else chapter.get("id")
            for bead in beads:
                # Gaps have their own quality workflow; this ledger is for
                # uncertain links that a reader can judge in context.
                if bead.get("conf") != "loose" or not bead.get("en") or not bead.get("zh"):
                    continue
                bead_id = bead.get("id")
                if not entry_id or not bead_id:
                    continue
                fingerprint = self._bead_fingerprint(bead)
                key = entry_id + "::" + bead_id
                saved = ledger["reviews"].get(key, {})
                decision = saved.get("decision") if saved.get("fingerprint") == fingerprint else None
                output.append({
                    "entry_id": entry_id, "entry_title": chapter.get("title", entry_id),
                    "bead_id": bead_id, "score": bead.get("score"),
                    "fingerprint": fingerprint, "decision": decision,
                })
        return output

    def alignment_reviews(self, book_id):
        with self._reviews_lock:
            ledger = self._load_alignment_review_ledger(book_id)
            items = self._alignment_review_candidates(book_id, ledger)
        counts = {"total": len(items), "confirmed": 0, "flagged": 0, "remaining": 0}
        for item in items:
            if item["decision"] in {"confirmed", "flagged"}:
                counts[item["decision"]] += 1
            else:
                counts["remaining"] += 1
        return {"schema_version": 1, "book_id": book_id,
                "updated_at": ledger.get("updated_at"),
                "counts": counts, "items": items}

    @staticmethod
    def _cloud_alignment_review_value(reviews):
        return {
            "schema_version": 1,
            "updated_at": reviews.get("updated_at"),
            "decisions": [{
                "entry_id": item["entry_id"],
                "bead_id": item["bead_id"],
                "fingerprint": item["fingerprint"],
                "decision": item.get("decision") or "unreviewed",
            } for item in reviews.get("items", [])],
        }

    def review_alignment(self, book_id, entry_id, bead_id, decision):
        self.require_writable()
        if decision not in {"confirmed", "flagged", "unreviewed"}:
            raise ValueError("decision must be confirmed, flagged, or unreviewed")
        if not isinstance(entry_id, str) or not isinstance(bead_id, str):
            raise ValueError("entry_id and bead_id are required")
        with self._reviews_lock:
            ledger = self._load_alignment_review_ledger(book_id)
            candidates = {(item["entry_id"], item["bead_id"]): item
                          for item in self._alignment_review_candidates(book_id, ledger)}
            candidate = candidates.get((entry_id, bead_id))
            if candidate is None:
                raise ValueError("alignment review target is not a current low-confidence link")
            key = entry_id + "::" + bead_id
            if decision == "unreviewed":
                ledger["reviews"].pop(key, None)
            else:
                ledger["reviews"][key] = {
                    "entry_id": entry_id, "bead_id": bead_id,
                    "fingerprint": candidate["fingerprint"], "score": candidate["score"],
                    "decision": decision, "updated_at": utc_now(),
                }
            ledger["updated_at"] = utc_now()
            atomic_json(self._alignment_review_path(book_id), ledger)
        return self.alignment_reviews(book_id)

    def oeb_path(self, book_id, side, relative):
        if side not in {"en", "zh"}:
            raise ValueError("invalid publication side")
        context = self._reader_context(book_id)
        root = os.path.abspath(context["paths"][side + "_oeb"])
        path = os.path.abspath(os.path.join(root, os.path.normpath(relative)))
        if os.path.commonpath([path, root]) != root:
            raise ValueError("invalid OEB resource path")
        if not os.path.isfile(path):
            raise FileNotFoundError(path)
        return path

    @staticmethod
    def _structure_summary(structure):
        candidates = {s["id"] for s in pairing._chapters(structure)}
        return {
            "metadata": structure.get("metadata", {}),
            "sections": [{
                "id": s["id"], "title": s["title"], "unit_type": s["unit_type"],
                "number": s.get("number"), "part_number": s.get("part_number"),
                "char_count": s["char_count"], "candidate": s["id"] in candidates,
                "promotable": s["char_count"] > 0,
                "preview": pairing.opening_preview(s),
            } for s in structure["sections"]],
        }

    def detail(self, book_id):
        state = self.store.get(book_id)
        result = self._public(state)
        if state["status"] in {"awaiting_structure_review", "structure_confirmed",
                               "queued", "aligning", "blocked", "failed", "ready"}:
            try:
                en, zh, paths = self._load_structures(state)
                with open(paths["profile"], encoding="utf-8") as f:
                    profile = json.load(f)
                result["structures"] = {"en": self._structure_summary(en),
                                        "zh": self._structure_summary(zh)}
                result["profile"] = profile
                if os.path.isfile(paths["report"]):
                    with open(paths["report"], encoding="utf-8") as f:
                        result["report"] = json.load(f)
            except (OSError, ValueError):
                pass
        return result

    def review(self, book_id, review, confirm=False):
        self.require_writable()
        state = self.store.get(book_id)
        if state["status"] in {"importing", "aligning", "queued", "ready"}:
            raise ValueError("structure cannot be edited while this job is %s" % state["status"])
        en, zh, paths = self._load_structures(state)
        review = dict(review or {})
        review["status"] = "reviewed" if confirm else "draft"
        if confirm:
            review["reviewed_at"] = utc_now()
        profile = pairing.build_profile(en, zh, review=review)
        if confirm:
            pairing.require_publishable(profile)
            pairing.write_profile(paths["profile"], profile)
            self.store.update(book_id, status="structure_confirmed", error=None,
                              progress={"percent": 100, "stage": "Structure confirmed"})
        else:
            pairing.write_profile(paths["profile"], profile)
            self.store.update(book_id, status="awaiting_structure_review", error=None,
                              progress={"percent": 100, "stage": "Structure draft saved"})
        return profile

    def run_alignment(self, book_id, model=None):
        self.require_writable()
        status = self.alignment_status()
        if not status.get("available"):
            if self.alignment_backend_name == "cloud":
                raise AlignmentUnavailableError(
                    "Cloud Alignment is scaffolded but is not configured for use")
            raise AlignmentUnavailableError(
                "Alignment Engine is not installed on this device")
        state = self.store.get(book_id)
        if state["status"] not in {"structure_confirmed", "blocked", "failed"}:
            raise ValueError("confirm the structure before running alignment")
        en, zh, paths = self._load_structures(state)
        with open(paths["profile"], encoding="utf-8") as f:
            profile = json.load(f)
        # Re-evaluate against current structure before allocating model/GPU work.
        checked = pairing.build_profile(en, zh, review=profile.get("review"))
        pairing.require_publishable(checked)
        pairing.write_profile(paths["profile"], checked)
        chosen_model = model or self.ollama_model
        if self.enable_refinement and not re.fullmatch(
                r"[A-Za-z0-9._:/-]{1,100}", chosen_model):
            raise ValueError("invalid Ollama model name")
        self.store.update(book_id, status="queued", error=None,
                          alignment={"model": chosen_model if self.enable_refinement else None,
                                     "refine": self.enable_refinement},
                          progress={"percent": 0, "stage": "Waiting for alignment worker"},
                          log=[])
        self._start_thread(book_id, self._alignment_job)
        return self.detail(book_id)

    def _alignment_job(self, book_id):
        with self._alignment_lock:
            state = self.store.update(book_id, status="aligning",
                                      progress={"percent": 1, "stage": "Starting alignment"})
            paths = self._paths(state)
            if self.alignment_backend_name == "cloud":
                self._cloud_alignment_job(state, paths)
                return
            command = self._alignment_process_command(state, paths)
            env = os.environ.copy()
            env["PYTHONUTF8"] = "1"
            env["PYTHONUNBUFFERED"] = "1"
            creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            try:
                proc = subprocess.Popen(
                    command, cwd=None if FROZEN else PROJECT, env=env,
                    text=True, encoding="utf-8", errors="replace",
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    creationflags=creationflags)
                with self._processes_lock:
                    self._processes[book_id] = proc
                log = []
                progress = state["progress"]
                for raw in iter(proc.stdout.readline, ""):
                    line = raw.rstrip()
                    if not line:
                        continue
                    log.append(line)
                    log = log[-400:]
                    progress = progress_from_line(line, progress)
                    self.store.update(book_id, progress=progress, log=log)
                returncode = proc.wait()
                report = None
                if os.path.isfile(paths["report"]):
                    with open(paths["report"], encoding="utf-8") as f:
                        report = json.load(f)
                if returncode == 0:
                    self.store.update(book_id, status="ready", report_summary=(report or {}).get("quality"),
                                      progress={"percent": 100, "stage": "Reader is ready"}, log=log)
                elif report and not report.get("quality", {}).get("alignment", {}).get("publishable", True):
                    self.store.update(book_id, status="blocked", report_summary=report.get("quality"),
                                      progress={"percent": 100, "stage": "Quality review required"},
                                      error="Alignment quality gate blocked publishing", log=log)
                else:
                    self.store.update(book_id, status="failed",
                                      progress={"percent": 100, "stage": "Alignment failed"},
                                      error=log[-1] if log else "alignment process failed", log=log)
            except Exception as exc:
                self.store.update(book_id, status="failed",
                                  progress={"percent": 100, "stage": "Alignment failed"},
                                  error=str(exc))
            finally:
                with self._processes_lock:
                    self._processes.pop(book_id, None)

    def _cloud_alignment_job(self, state, paths):
        """Run through an injected cloud transport once a service is available."""
        book_id = state["id"]

        def progress(update, log_line=None):
            changes = {"progress": update}
            if log_line:
                current = self.store.get(book_id).get("log", [])
                changes["log"] = (current + [log_line])[-400:]
            self.store.update(book_id, **changes)

        try:
            result = self.cloud_alignment.run(
                state, paths, self.data_dir, progress)
            report = result.get("report") if isinstance(result, dict) else None
            if not isinstance(report, dict):
                raise ValueError("Cloud Alignment returned no verified report")
            if report and not report.get("quality", {}).get(
                    "alignment", {}).get("publishable", True):
                self.store.update(
                    book_id, status="blocked", report_summary=report.get("quality"),
                    progress={"percent": 100, "stage": "Quality review required"},
                    error="Alignment quality gate blocked publishing")
            else:
                self.store.update(
                    book_id, status="ready",
                    report_summary=(report or {}).get("quality"),
                    progress={"percent": 100, "stage": "Reader is ready"})
        except Exception as exc:
            self.store.update(
                book_id, status="failed",
                progress={"percent": 100, "stage": "Cloud alignment failed"},
                error=str(exc))

    def _alignment_process_command(self, state, paths):
        command = self.alignment_command + [
            "--en", state["paths"]["source"],
            "--zh", state["paths"]["translation"],
            "--book-id", state["id"],
            "--display-title", state["title"],
            "--work-dir", paths["work_root"],
            "--data-dir", self.data_dir,
        ]
        if state["alignment"].get("refine"):
            command += ["--refine", "--llm-model", state["alignment"]["model"]]
        if self.calibre:
            command += ["--calibre", self.calibre]
        if self.device:
            command += ["--device", self.device]
        return command

    def shutdown(self):
        with self._processes_lock:
            running = list(self._processes.items())
        for book_id, proc in running:
            if proc.poll() is not None:
                continue
            try:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                   capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
                else:
                    proc.terminate()
                self.store.update(book_id, status="failed",
                                  progress={"percent": 100, "stage": "Alignment was interrupted"},
                                  error="The app closed during alignment. It is safe to retry.")
            except (OSError, KeyError):
                pass


def make_handler(library):
    class Handler(BaseHTTPRequestHandler):
        server_version = "ParallelEditions/1.0"

        def log_message(self, fmt, *args):
            return

        def _send(self, status, data, content_type, cache="no-store", headers=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def _json(self, status, payload, headers=None):
            self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8", headers=headers)

        def _body(self, maximum=2 * 1024 * 1024):
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > maximum:
                raise ValueError("request body is empty or too large")
            return self.rfile.read(length)

        def _request_json(self):
            return json.loads(self._body().decode("utf-8"))

        def _bearer(self):
            value = self.headers.get("Authorization", "")
            if value.startswith("Bearer ") and value[7:].strip():
                return value[7:].strip()
            cookie = SimpleCookie()
            try:
                cookie.load(self.headers.get("Cookie", ""))
                token = cookie.get("pe_access")
                if token and token.value:
                    return token.value
            except CookieError:
                pass
            raise cloud_library.CloudAuthError("sign in to continue")

        def _require_user(self):
            token = self._bearer()
            return token, library.cloud_user(token)

        @staticmethod
        def _session_cookie(result):
            token = result.get("access_token") if isinstance(result, dict) else None
            if not token:
                return None
            maximum = max(60, min(int(result.get("expires_in") or 3600), 86400))
            return ("pe_access=%s; HttpOnly; SameSite=Strict; Path=/; Max-Age=%d"
                    % (token, maximum))

        @staticmethod
        def _clear_session_cookie():
            return "pe_access=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"

        def _static(self, path):
            routes = {"/": "app.html", "/app.html": "app.html",
                      "/reader": "reader.html", "/reader.html": "reader.html"}
            if path in routes:
                file_path = os.path.join(RESOURCE_ROOT, routes[path])
            elif path.startswith("/data/"):
                relative = os.path.normpath(unquote(path[len("/data/"):])).replace("\\", "/")
                if relative.startswith("../") or relative == "..":
                    self.send_error(403)
                    return
                file_path = os.path.abspath(os.path.join(library.data_dir, relative))
                if os.path.commonpath([file_path, library.data_dir]) != library.data_dir:
                    self.send_error(403)
                    return
            else:
                self.send_error(404)
                return
            if not os.path.isfile(file_path):
                self.send_error(404)
                return
            with open(file_path, "rb") as f:
                data = f.read()
            content_type = mimetypes.guess_type(file_path)[0] or "application/octet-stream"
            if file_path.endswith(".html"):
                content_type = "text/html; charset=utf-8"
            elif file_path.endswith(".json"):
                content_type = "application/json; charset=utf-8"
            self._send(200, data, content_type)

        def _oeb(self, book_id, side, relative):
            file_path = library.oeb_path(book_id, side, unquote(relative))
            with open(file_path, "rb") as f:
                data = f.read()
            content_type = mimetypes.guess_type(file_path)[0] or "application/octet-stream"
            if file_path.lower().endswith((".html", ".htm", ".xhtml")):
                content_type = "application/xhtml+xml; charset=utf-8"
            self._send(200, data, content_type, cache="private, max-age=300", headers={
                "Content-Security-Policy": (
                    "default-src 'self' data: blob:; script-src 'none'; "
                    "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
                    "font-src 'self' data:; object-src 'none'; frame-ancestors 'self'"),
            })

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                public_paths = {"/", "/app.html", "/auth/callback", "/api/config",
                                "/api/cloud/auth/providers"}
                if ((path.startswith("/api/") and path not in public_paths)
                        or path in {"/reader", "/reader.html"}
                        or path.startswith("/data/")):
                    self._require_user()
                if path == "/api/config":
                    self._json(200, {"languages": LANGUAGES,
                                     "supported_pair": list(SUPPORTED_PAIR),
                                     "default_model": library.ollama_model,
                                     "read_only": library.read_only,
                                     "alignment": library.alignment_status(),
                                     "cloud": {
                                         "enabled": library.cloud_enabled,
                                         "provider": "supabase" if library.cloud_enabled else None,
                                     }})
                elif path == "/api/cloud/auth/providers":
                    self._json(200, {"providers":
                                     library._cloud_required().auth_providers()})
                elif path == "/api/account":
                    token = self._bearer()
                    self._json(200, {"account": library.cloud_account(token)}, headers={
                        "Set-Cookie": "pe_access=%s; HttpOnly; SameSite=Strict; Path=/; Max-Age=3600"
                                      % token,
                    })
                elif path == "/api/books":
                    self._json(200, {"books": library.list_books(),
                                     "read_only": library.read_only})
                elif path == "/api/cloud/books":
                    self._json(200, {"books": library.cloud_books(self._bearer())})
                elif (match := re.fullmatch(
                        r"/api/cloud/books/([a-z0-9][a-z0-9-]*)/state", path)):
                    self._json(200, {"state": library.cloud_reader_state(
                        match.group(1), self._bearer())})
                elif re.fullmatch(r"/api/books/[a-z0-9][a-z0-9-]*/publication", path):
                    book_id = path.split("/")[3]
                    self._json(200, library.publication(book_id))
                elif re.fullmatch(r"/api/books/[a-z0-9][a-z0-9-]*/publication-entry", path):
                    book_id = path.split("/")[3]
                    entry_id = parse_qs(parsed.query).get("entry", [""])[0]
                    if not entry_id:
                        raise ValueError("entry query parameter is required")
                    self._json(200, library.publication_entry(book_id, entry_id))
                elif re.fullmatch(r"/api/books/[a-z0-9][a-z0-9-]*/alignment-reviews", path):
                    book_id = path.split("/")[3]
                    self._json(200, library.alignment_reviews(book_id))
                elif re.fullmatch(r"/api/books/[a-z0-9][a-z0-9-]*/alignment-corrections", path):
                    book_id = path.split("/")[3]
                    self._json(200, library.alignment_corrections(book_id))
                elif re.fullmatch(r"/api/books/[a-z0-9][a-z0-9-]*/alignment-document", path):
                    book_id = path.split("/")[3]
                    entry_id = parse_qs(parsed.query).get("entry", [""])[0]
                    if not entry_id:
                        raise ValueError("entry query parameter is required")
                    self._json(200, library.alignment_document(book_id, entry_id))
                elif (match := re.fullmatch(
                        r"/api/books/([a-z0-9][a-z0-9-]*)/oeb/(en|zh)/(.+)", path)):
                    self._oeb(*match.groups())
                elif re.fullmatch(r"/api/books/[a-z0-9][a-z0-9-]*", path):
                    self._json(200, library.detail(path.rsplit("/", 1)[-1]))
                elif path == "/auth/callback":
                    self._static("/")
                else:
                    self._static(path)
            except KeyError:
                self._json(404, {"error": "book not found"})
            except FileNotFoundError:
                self._json(404, {"error": "publication resource not found"})
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
            except cloud_library.CloudAuthError as exc:
                self._json(401, {"error": str(exc)})
            except cloud_library.CloudLibraryError as exc:
                body = {"error": str(exc)}
                if getattr(exc, "code", None):
                    body["code"] = exc.code
                self._json(400, body)
            except Exception as exc:
                self._json(500, {"error": str(exc)})

        def do_POST(self):
            path = urlparse(self.path).path
            try:
                if path == "/api/cloud/auth/sign-out":
                    self._json(200, {"signed_out": True}, headers={
                        "Set-Cookie": self._clear_session_cookie(),
                    })
                    return
                if path in {"/api/cloud/auth/sign-in", "/api/cloud/auth/sign-up",
                            "/api/cloud/auth/refresh", "/api/cloud/auth/oauth-url",
                            "/api/cloud/auth/exchange",
                            "/api/cloud/auth/request-password-reset",
                            "/api/cloud/auth/resend-signup"}:
                    client = library._cloud_required()
                    payload = self._request_json()
                    port = self.server.server_address[1]
                    redirect_to = "http://127.0.0.1:%d/auth/callback" % port
                    if path.endswith("sign-in"):
                        result = client.sign_in(payload.get("email"), payload.get("password"))
                    elif path.endswith("sign-up"):
                        result = client.sign_up(
                            payload.get("email"), payload.get("password"), redirect_to,
                            payload.get("code_challenge"))
                    elif path.endswith("oauth-url"):
                        result = {"url": client.oauth_url(
                            payload.get("provider"), redirect_to,
                            payload.get("code_challenge"))}
                    elif path.endswith("exchange"):
                        result = client.exchange_code(
                            payload.get("code"), payload.get("code_verifier"))
                    elif path.endswith("request-password-reset"):
                        result = client.request_password_reset(
                            payload.get("email"), redirect_to,
                            payload.get("code_challenge"))
                    elif path.endswith("resend-signup"):
                        result = client.resend_signup(
                            payload.get("email"), redirect_to,
                            payload.get("code_challenge"))
                    else:
                        result = client.refresh(payload.get("refresh_token"))
                    headers = {}
                    session_cookie = self._session_cookie(result)
                    if session_cookie:
                        headers["Set-Cookie"] = session_cookie
                    self._json(200, result, headers=headers)
                    return
                self._require_user()
                if path == "/api/alignment/refresh":
                    self._json(200, library.alignment_status(refresh=True))
                    return
                if path == "/api/cloud/auth/link-url":
                    client = library._cloud_required()
                    payload = self._request_json()
                    port = self.server.server_address[1]
                    redirect_to = "http://127.0.0.1:%d/auth/callback" % port
                    self._json(200, {"url": client.link_identity_url(
                        self._bearer(), payload.get("provider"), redirect_to,
                        payload.get("code_challenge"))})
                    return
                if path == "/api/cloud/auth/reauthenticate":
                    self._json(200, library._cloud_required().reauthenticate(
                        self._bearer()))
                    return
                if path == "/api/cloud/auth/update-password":
                    payload = self._request_json()
                    account = library.update_cloud_password(
                        self._bearer(), payload.get("password"),
                        nonce=payload.get("nonce"),
                        current_password=payload.get("current_password"))
                    self._json(200, {"account": account})
                    return
                cloud_action = re.fullmatch(
                    r"/api/cloud/books/([a-z0-9][a-z0-9-]*)/(publish|download|state)", path)
                if cloud_action:
                    book_id, action = cloud_action.groups()
                    token = self._bearer()
                    if action == "publish":
                        self._json(200, library.publish_cloud_book(book_id, token))
                    elif action == "download":
                        self._json(200, library.download_cloud_book(book_id, token))
                    else:
                        payload = self._request_json()
                        self._json(200, library.save_cloud_reader_state(
                            book_id, token, payload.get("state_key"),
                            payload.get("value"), payload.get("device_id")))
                    return
                if path == "/api/books":
                    body = self._body(MAX_UPLOAD_BYTES)
                    fields, files = parse_multipart(self.headers.get("Content-Type", ""), body)
                    created = library.create_book(
                        fields.get("title"), fields.get("source_language"),
                        fields.get("translation_language"), files.get("source_epub"),
                        files.get("translation_epub"))
                    self._json(201, created)
                    return
                review_match = re.fullmatch(
                    r"/api/books/([a-z0-9][a-z0-9-]*)/alignment-reviews", path)
                if review_match:
                    payload = self._request_json()
                    self._json(200, library.review_alignment(
                        review_match.group(1), payload.get("entry_id"),
                        payload.get("bead_id"), payload.get("decision")))
                    return
                correction_match = re.fullmatch(
                    r"/api/books/([a-z0-9][a-z0-9-]*)/alignment-corrections", path)
                if correction_match:
                    payload = self._request_json()
                    self._json(200, library.save_alignment_correction(
                        correction_match.group(1), payload.get("entry_id"),
                        payload.get("beads"), payload.get("effective_fingerprint"),
                        bool(payload.get("reset"))))
                    return
                correction_sync_match = re.fullmatch(
                    r"/api/books/([a-z0-9][a-z0-9-]*)/alignment-corrections/sync", path)
                if correction_sync_match:
                    payload = self._request_json()
                    self._json(200, library.replace_alignment_corrections(
                        correction_sync_match.group(1), payload.get("snapshot"),
                        payload.get("cloud_updated_at"),
                        payload.get("expected_local_updated_at"), True))
                    return
                correction_preview_match = re.fullmatch(
                    r"/api/books/([a-z0-9][a-z0-9-]*)/alignment-corrections/preview",
                    path)
                if correction_preview_match:
                    payload = self._request_json()
                    self._json(200, library.preview_alignment_correction(
                        correction_preview_match.group(1), payload.get("entry_id"),
                        payload.get("beads"), payload.get("effective_fingerprint")))
                    return
                match = re.fullmatch(
                    r"/api/books/([a-z0-9][a-z0-9-]*)/(review/preview|review/confirm|run)", path)
                if not match:
                    self._json(404, {"error": "endpoint not found"})
                    return
                book_id, action = match.groups()
                payload = self._request_json()
                if action == "review/preview":
                    self._json(200, {"profile": library.review(book_id, payload.get("review"), False)})
                elif action == "review/confirm":
                    self._json(200, {"profile": library.review(book_id, payload.get("review"), True),
                                     "book": library.detail(book_id)})
                else:
                    self._json(202, library.run_alignment(book_id, payload.get("model")))
            except KeyError:
                self._json(404, {"error": "book not found"})
            except LibraryReadOnlyError as exc:
                self._json(423, {"error": str(exc)})
            except LibraryLockError as exc:
                self._json(409, {"error": str(exc)})
            except AlignmentUnavailableError as exc:
                self._json(503, {"error": str(exc)})
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                self._json(400, {"error": str(exc)})
            except cloud_library.CloudAuthError as exc:
                self._json(401, {"error": str(exc)})
            except cloud_library.CloudLibraryError as exc:
                body = {"error": str(exc)}
                if getattr(exc, "code", None):
                    body["code"] = exc.code
                self._json(400, body)
            except Exception as exc:
                self._json(500, {"error": str(exc)})

        def do_DELETE(self):
            path = urlparse(self.path).path
            try:
                self._require_user()
                identity = re.fullmatch(
                    r"/api/cloud/auth/identities/([0-9a-fA-F-]{36})", path)
                if identity:
                    self._json(200, {"account": library.unlink_cloud_identity(
                        self._bearer(), identity.group(1))})
                    return
                cloud_download = re.fullmatch(
                    r"/api/cloud/books/([a-z0-9][a-z0-9-]*)/download", path)
                if cloud_download:
                    self._json(200, library.remove_cloud_download(cloud_download.group(1)))
                    return
                match = re.fullmatch(r"/api/books/([a-z0-9][a-z0-9-]*)", path)
                if not match:
                    self._json(404, {"error": "endpoint not found"})
                    return
                self._json(200, library.cancel_job(match.group(1)))
            except KeyError:
                self._json(404, {"error": "book not found"})
            except LibraryReadOnlyError as exc:
                self._json(423, {"error": str(exc)})
            except LibraryLockError as exc:
                self._json(409, {"error": str(exc)})
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
            except cloud_library.CloudAuthError as exc:
                self._json(401, {"error": str(exc)})
            except cloud_library.CloudLibraryError as exc:
                body = {"error": str(exc)}
                if getattr(exc, "code", None):
                    body["code"] = exc.code
                self._json(400, body)
            except Exception as exc:
                self._json(500, {"error": str(exc)})

    return Handler


def parse_args(argv=None):
    if FROZEN:
        load_packaged_cloud_config()
    else:
        load_local_environment()
    ap = argparse.ArgumentParser(description="Local Parallel Editions application")
    ap.add_argument("--version", action="version", version="%(prog)s " + APP_VERSION)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--library-root",
                    help="portable synced library; uses its data/ and jobs/ subdirectories")
    ap.add_argument("--job-root", help="job storage (legacy/advanced override)")
    ap.add_argument("--data-dir", help="reader data storage (legacy/advanced override)")
    ap.add_argument("--calibre", help="path to ebook-convert")
    ap.add_argument("--device", choices=["cuda", "mps", "cpu"])
    ap.add_argument("--ollama-model", default="qwen3.5:9b")
    ap.add_argument("--alignment-engine",
                    help="optional Alignment Engine executable; omitted in Core-only installs")
    ap.add_argument(
        "--alignment-backend", choices=alignment_backend.SUPPORTED_BACKENDS,
        default=os.environ.get("PARALLEL_EDITIONS_ALIGNMENT_BACKEND", "local"),
        help="alignment execution target; cloud is a disabled integration scaffold")
    ap.add_argument(
        "--alignment-cloud-url",
        default=os.environ.get("PARALLEL_EDITIONS_ALIGNMENT_CLOUD_URL"),
        help="future hosted alignment API endpoint (no EPUB is uploaded in this release)")
    ap.add_argument("--enable-refinement", action="store_true",
                    help="enable optional Ollama refinement after Bertalign")
    ap.add_argument("--supabase-url", default=os.environ.get("PARALLEL_EDITIONS_SUPABASE_URL"),
                    help="Supabase project URL for the optional cloud content library")
    ap.add_argument("--supabase-key", default=os.environ.get("PARALLEL_EDITIONS_SUPABASE_KEY"),
                    help="Supabase publishable/anon key (never use a service-role key)")
    ap.add_argument("--cloud-bucket", default=os.environ.get(
        "PARALLEL_EDITIONS_CLOUD_BUCKET", cloud_library.DEFAULT_BUCKET))
    ap.add_argument("--cloud-cache", help="local cache for immutable cloud book packages")
    ap.add_argument("--read-only", action="store_true",
                    help="serve a synced library without permitting imports or alignment changes")
    ap.add_argument("--force-library-lock", action="store_true",
                    help="replace a stale synced writer lock after checking every other device")
    ap.add_argument("--no-open-browser", action="store_true")
    args = ap.parse_args(argv)
    if args.library_root and (args.job_root or args.data_dir):
        ap.error("--library-root cannot be combined with --job-root or --data-dir")
    if args.force_library_lock and (not args.library_root or args.read_only):
        ap.error("--force-library-lock requires a writable --library-root")
    if args.library_root:
        args.library_root = os.path.abspath(os.path.expanduser(args.library_root))
        args.job_root = os.path.join(args.library_root, "jobs")
        args.data_dir = os.path.join(args.library_root, "data")
    else:
        if FROZEN:
            default_root = user_data_root()
            default_jobs = os.path.join(default_root, "jobs")
            default_data = os.path.join(default_root, "data")
        else:
            default_jobs = os.path.join(PROJECT, "work", "app-library")
            default_data = os.path.join(PROJECT, "data")
        args.job_root = os.path.abspath(args.job_root or default_jobs)
        args.data_dir = os.path.abspath(args.data_dir or default_data)
        if FROZEN:
            seed_packaged_reader_data(args.data_dir)
    args.alignment_command = alignment_engine_command(args.alignment_engine)
    args.cloud_alignment = alignment_backend.CloudAlignmentBackend(
        endpoint=args.alignment_cloud_url)
    if bool(args.supabase_url) != bool(args.supabase_key):
        ap.error("--supabase-url and --supabase-key must be configured together")
    if args.cloud_cache:
        args.cloud_cache = os.path.abspath(os.path.expanduser(args.cloud_cache))
    elif FROZEN:
        args.cloud_cache = os.path.join(user_data_root(), "cloud-cache")
    else:
        args.cloud_cache = os.path.join(PROJECT, "work", "cloud-cache")
    args.cloud = (cloud_library.SupabaseContentLibrary(
        args.supabase_url, args.supabase_key, args.cloud_bucket)
        if args.supabase_url else None)
    return args


def main():
    args = parse_args()
    writer_lock = None
    library = None
    server = None
    try:
        if args.library_root and not args.read_only:
            writer_lock = LibraryWriterLock(args.library_root).acquire(
                force=args.force_library_lock)
        library = LocalLibrary(
            args.job_root, args.data_dir, args.calibre, args.device,
            args.ollama_model, args.read_only, writer_lock,
            alignment_command=args.alignment_command,
            alignment_resolver=lambda: alignment_engine_command(args.alignment_engine),
            alignment_backend_name=args.alignment_backend,
            cloud_alignment=args.cloud_alignment,
            enable_refinement=args.enable_refinement,
            cloud=args.cloud, cloud_cache_root=args.cloud_cache)
        server = ThreadingHTTPServer((args.host, args.port), make_handler(library))
        url = "http://%s:%d/" % server.server_address
        mode = "read-only" if args.read_only else "writable"
        print("Parallel Editions (%s): %s" % (mode, url), flush=True)
        if not args.no_open_browser:
            webbrowser.open(url)
        server.serve_forever()
    except LibraryLockError as exc:
        print("Cannot open writable synced library: %s" % exc, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        pass
    finally:
        if library:
            library.shutdown()
        if server:
            server.server_close()
        if writer_lock:
            writer_lock.release()


if __name__ == "__main__":
    sys.exit(main())
