# -*- coding: utf-8 -*-
"""Immutable reader packages and a small Supabase content-library client.

The cloud boundary deliberately excludes uploads, alignment logs and model work.
Cloud objects contain only what another device needs to open a published book.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path


PACKAGE_SCHEMA_VERSION = 1
PACKAGE_MIME = "application/vnd.parallel-editions.book+zip"
DEFAULT_BUCKET = "parallel-editions"
MAX_FREE_TIER_OBJECT_BYTES = 48 * 1024 * 1024
BOOK_ID_RE = re.compile(r"[a-z0-9][a-z0-9-]*\Z")
OAUTH_PROVIDERS = frozenset({"google", "facebook"})
PKCE_VALUE_RE = re.compile(r"[A-Za-z0-9._~-]{43,128}\Z")
IDENTITY_ID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\Z",
    re.IGNORECASE)


class CloudLibraryError(RuntimeError):
    """A safe, user-facing cloud content-library error."""

    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


class CloudAuthError(CloudLibraryError):
    """The supplied user session is missing, expired, or not authorized."""


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"),
                      sort_keys=True).encode("utf-8")


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def jwt_subject(token):
    """Read a JWT subject for object naming; Supabase still verifies the token."""
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        subject = json.loads(base64.urlsafe_b64decode(payload).decode("utf-8"))["sub"]
    except (IndexError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise CloudLibraryError("cloud session is invalid; sign in again") from exc
    if not re.fullmatch(r"[A-Za-z0-9-]{8,128}", str(subject)):
        raise CloudLibraryError("cloud session has an invalid user identifier")
    return str(subject)


class ContentPackage:
    """Build and install versioned reader-only ``.pebook`` archives."""

    def __init__(self, job_root, data_dir, cache_root, max_bytes=MAX_FREE_TIER_OBJECT_BYTES):
        self.job_root = os.path.abspath(job_root)
        self.data_dir = os.path.abspath(data_dir)
        self.cache_root = os.path.abspath(cache_root)
        self.max_bytes = int(max_bytes)

    @staticmethod
    def _zip_file(archive, source, arcname):
        # A fixed timestamp and sorted traversal make unchanged publications
        # produce the same content hash on every device.
        info = zipfile.ZipInfo(arcname.replace(os.sep, "/"), (1980, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o600 << 16
        with open(source, "rb") as handle:
            archive.writestr(info, handle.read())

    @classmethod
    def _zip_tree(cls, archive, source_root, archive_root):
        if not os.path.isdir(source_root):
            raise CloudLibraryError("published reader artifact is missing: " + source_root)
        for path in sorted(Path(source_root).rglob("*")):
            if path.is_file():
                relative = path.relative_to(source_root).as_posix()
                cls._zip_file(archive, str(path), archive_root.rstrip("/") + "/" + relative)

    def build(self, state, manifest_book):
        book_id = state.get("id", "")
        if not BOOK_ID_RE.fullmatch(book_id) or state.get("status") != "ready":
            raise CloudLibraryError("only a ready local book can be published")
        if not manifest_book:
            raise CloudLibraryError("published book is missing from the reader manifest")

        job_dir = os.path.join(self.job_root, book_id)
        pipeline = os.path.join(job_dir, "pipeline", book_id)
        required_files = {
            "publication/en/structure.json": os.path.join(pipeline, "en", "structure.json"),
            "publication/zh/structure.json": os.path.join(pipeline, "zh", "structure.json"),
            "publication/structure-profile.json": os.path.join(pipeline, "structure-profile.json"),
        }
        for source in required_files.values():
            if not os.path.isfile(source):
                raise CloudLibraryError("full EPUB publication artifacts are unavailable")

        metadata = {
            "schema_version": PACKAGE_SCHEMA_VERSION,
            "book": {
                "id": book_id,
                "title": state.get("title") or manifest_book.get("title") or book_id,
                "source_language": state.get("source_language", "en"),
                "translation_language": state.get("translation_language", "zh"),
                "created_at": state.get("created_at"),
            },
            "manifest_book": manifest_book,
        }
        os.makedirs(self.cache_root, exist_ok=True)
        handle, temporary = tempfile.mkstemp(prefix=book_id + "-", suffix=".tmp",
                                             dir=self.cache_root)
        os.close(handle)
        try:
            with zipfile.ZipFile(temporary, "w", allowZip64=True) as archive:
                info = zipfile.ZipInfo("metadata.json", (1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(info, _json_bytes(metadata))
                for arcname, source in sorted(required_files.items()):
                    self._zip_file(archive, source, arcname)
                self._zip_tree(archive, os.path.join(pipeline, "en", "oeb"),
                               "publication/en/oeb")
                self._zip_tree(archive, os.path.join(pipeline, "zh", "oeb"),
                               "publication/zh/oeb")
                self._zip_tree(archive, os.path.join(self.data_dir, book_id), "reader")
            size = os.path.getsize(temporary)
            if size > self.max_bytes:
                raise CloudLibraryError(
                    "published book is %.1f MB; the configured cloud object limit is %.1f MB"
                    % (size / 1024 / 1024, self.max_bytes / 1024 / 1024))
            version = _sha256(temporary)
            destination = os.path.join(self.cache_root, version + ".pebook")
            if os.path.exists(destination):
                os.remove(temporary)
            else:
                os.replace(temporary, destination)
            return {
                "path": destination, "version": version, "size_bytes": size,
                "metadata": metadata,
            }
        finally:
            try:
                os.remove(temporary)
            except OSError:
                pass

    @staticmethod
    def inspect(package_path, expected_version=None):
        if expected_version and _sha256(package_path) != expected_version:
            raise CloudLibraryError("downloaded book failed its integrity check")
        try:
            with zipfile.ZipFile(package_path) as archive:
                names = archive.namelist()
                if len(names) > 50000 or sum(item.file_size for item in archive.infolist()) > 1024 ** 3:
                    raise CloudLibraryError("book package expands beyond the safe local limit")
                for name in names:
                    pure = Path(name.replace("\\", "/"))
                    if pure.is_absolute() or ".." in pure.parts:
                        raise CloudLibraryError("book package contains an unsafe path")
                metadata = json.loads(archive.read("metadata.json").decode("utf-8"))
        except (KeyError, OSError, ValueError, zipfile.BadZipFile,
                json.JSONDecodeError) as exc:
            raise CloudLibraryError("downloaded book package is invalid") from exc
        book_id = metadata.get("book", {}).get("id", "")
        if metadata.get("schema_version") != PACKAGE_SCHEMA_VERSION or not BOOK_ID_RE.fullmatch(book_id):
            raise CloudLibraryError("downloaded book package uses an unsupported format")
        required = {
            "metadata.json", "publication/en/structure.json",
            "publication/zh/structure.json", "publication/structure-profile.json",
        }
        if not required.issubset(names):
            raise CloudLibraryError("downloaded book package is incomplete")
        return metadata

    @staticmethod
    def _swap_tree(staging, destination):
        """Swap a prepared tree while retaining a rollback directory."""
        backup = None
        if os.path.isdir(destination):
            parent = os.path.dirname(destination)
            backup = tempfile.mkdtemp(prefix=".previous-", dir=parent)
            os.rmdir(backup)
            os.replace(destination, backup)
        try:
            os.replace(staging, destination)
        except Exception:
            if backup and os.path.isdir(backup) and not os.path.exists(destination):
                os.replace(backup, destination)
            raise
        return backup

    @staticmethod
    def _restore_tree(destination, backup):
        if not backup:
            shutil.rmtree(destination, ignore_errors=True)
            return
        failed = destination + ".failed"
        try:
            if os.path.exists(failed):
                shutil.rmtree(failed, ignore_errors=True)
            if os.path.exists(destination):
                os.replace(destination, failed)
            os.replace(backup, destination)
        finally:
            shutil.rmtree(failed, ignore_errors=True)

    def install(self, package_path, version, atomic_json):
        metadata = self.inspect(package_path, version)
        book = metadata["book"]
        book_id = book["id"]
        destination = os.path.join(self.job_root, book_id)
        if os.path.isdir(destination):
            try:
                with open(os.path.join(destination, "job.json"), encoding="utf-8") as handle:
                    existing = json.load(handle)
            except (OSError, ValueError):
                existing = {}
            cloud = existing.get("cloud", {})
            if not cloud.get("downloaded") and cloud.get("version") != version:
                raise CloudLibraryError(
                    "a locally created book with the same identifier already exists")
            if cloud.get("version") == version:
                return metadata

        os.makedirs(self.job_root, exist_ok=True)
        os.makedirs(self.data_dir, exist_ok=True)
        staging = tempfile.mkdtemp(prefix="." + book_id + "-", dir=self.job_root)
        data_staging = tempfile.mkdtemp(prefix="." + book_id + "-", dir=self.data_dir)
        try:
            with zipfile.ZipFile(package_path) as archive:
                for name in archive.namelist():
                    if name.startswith("publication/"):
                        relative = name[len("publication/"):]
                        target = os.path.join(staging, "pipeline", book_id, *Path(relative).parts)
                    elif name.startswith("reader/"):
                        relative = name[len("reader/"):]
                        target = os.path.join(data_staging, *Path(relative).parts)
                    else:
                        continue
                    if name.endswith("/"):
                        os.makedirs(target, exist_ok=True)
                        continue
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    with archive.open(name) as source, open(target, "wb") as output:
                        shutil.copyfileobj(source, output)

            state = {
                "schema_version": 1, "id": book_id, "title": book.get("title") or book_id,
                "source_language": book.get("source_language", "en"),
                "translation_language": book.get("translation_language", "zh"),
                "status": "ready", "created_at": book.get("created_at"),
                "progress": {"percent": 100, "stage": "Downloaded for offline reading"},
                "log": [], "cloud": {"version": version, "downloaded": True},
            }
            atomic_json(os.path.join(staging, "job.json"), state)

            data_destination = os.path.join(self.data_dir, book_id)
            job_backup = self._swap_tree(staging, destination)
            try:
                data_backup = self._swap_tree(data_staging, data_destination)
            except Exception:
                self._restore_tree(destination, job_backup)
                raise
            if job_backup:
                shutil.rmtree(job_backup, ignore_errors=True)
            if data_backup:
                shutil.rmtree(data_backup, ignore_errors=True)
            return metadata
        finally:
            shutil.rmtree(staging, ignore_errors=True)
            shutil.rmtree(data_staging, ignore_errors=True)


class SupabaseContentLibrary:
    """Minimal REST client; the desktop app never receives a service-role key."""

    def __init__(self, url, publishable_key, bucket=DEFAULT_BUCKET, timeout=60):
        self.url = (url or "").rstrip("/")
        self.key = publishable_key or ""
        self.bucket = bucket or DEFAULT_BUCKET
        self.timeout = timeout
        if not self.url.startswith("https://") or not self.key:
            raise ValueError("Supabase URL and publishable key are required")

    def _request(self, method, path, token, body=None, content_type="application/json",
                 headers=None, expected=(200, 201)):
        request_headers = {
            "apikey": self.key, "Authorization": "Bearer " + token,
            "Content-Type": content_type,
        }
        request_headers.update(headers or {})
        data = body if isinstance(body, (bytes, bytearray)) else (
            _json_bytes(body) if body is not None else None)
        request = urllib.request.Request(self.url + path, data=data,
                                         headers=request_headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = response.read()
                if response.status not in expected:
                    raise CloudLibraryError("cloud request failed (%d)" % response.status)
                return payload
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            error_code = None
            try:
                parsed = json.loads(detail)
                error_code = parsed.get("code") or parsed.get("error_code")
                detail = parsed.get("message") or parsed.get("msg") or parsed.get("error") or detail
            except (ValueError, TypeError):
                pass
            if exc.code in (401, 403):
                raise CloudAuthError("your session expired; sign in again") from exc
            raise CloudLibraryError(
                "cloud request failed: " + str(detail)[:300], error_code) from exc
        except urllib.error.URLError as exc:
            raise CloudLibraryError("cloud library is unreachable; local reading is still available") from exc

    def _auth_request(self, path, body):
        headers = {"apikey": self.key, "Content-Type": "application/json"}
        request = urllib.request.Request(self.url + path, data=_json_bytes(body),
                                         headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return self._json(response.read())
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            try:
                parsed = json.loads(detail)
                detail = (parsed.get("msg") or parsed.get("message") or
                          parsed.get("error_description") or parsed.get("error") or detail)
            except (ValueError, TypeError):
                pass
            raise CloudLibraryError(str(detail)[:300]) from exc
        except urllib.error.URLError as exc:
            raise CloudLibraryError("cloud sign-in is unavailable") from exc

    def _auth_get(self, path):
        request = urllib.request.Request(
            self.url + path, headers={"apikey": self.key}, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return self._json(response.read())
        except (urllib.error.HTTPError, urllib.error.URLError) as exc:
            raise CloudLibraryError("cloud sign-in is unavailable") from exc

    @staticmethod
    def _json(payload):
        return json.loads(payload.decode("utf-8")) if payload else None

    def sign_in(self, email, password):
        if not email or not password:
            raise CloudLibraryError("email and password are required")
        return self._auth_request("/auth/v1/token?grant_type=password",
                                  {"email": email, "password": password})

    @staticmethod
    def _auth_callback(redirect_to):
        parsed = urllib.parse.urlparse(redirect_to or "")
        if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}
                or parsed.path != "/auth/callback"):
            raise CloudLibraryError("authentication callback must use the local app")
        return redirect_to

    @staticmethod
    def _password(password):
        if not isinstance(password, str) or len(password) < 8:
            raise CloudLibraryError("password must be at least 8 characters")
        return password

    def sign_up(self, email, password, redirect_to=None, code_challenge=None):
        if not email or not password:
            raise CloudLibraryError("email and password are required")
        body = {"email": email, "password": self._password(password)}
        path = "/auth/v1/signup"
        if redirect_to is not None or code_challenge is not None:
            redirect_to = self._auth_callback(redirect_to)
            if not PKCE_VALUE_RE.fullmatch(str(code_challenge or "")):
                raise CloudLibraryError("account confirmation challenge is invalid")
            path += "?" + urllib.parse.urlencode({"redirect_to": redirect_to})
            body.update({
                "code_challenge": code_challenge,
                "code_challenge_method": "s256",
            })
        return self._auth_request(path, body)

    def request_password_reset(self, email, redirect_to, code_challenge):
        if not email:
            raise CloudLibraryError("email is required")
        redirect_to = self._auth_callback(redirect_to)
        if not PKCE_VALUE_RE.fullmatch(str(code_challenge or "")):
            raise CloudLibraryError("password reset challenge is invalid")
        path = "/auth/v1/recover?" + urllib.parse.urlencode({"redirect_to": redirect_to})
        self._auth_request(path, {
            "email": email,
            "code_challenge": code_challenge,
            "code_challenge_method": "s256",
        })
        # Keep this deliberately neutral so callers cannot enumerate accounts.
        return {"sent": True}

    def resend_signup(self, email, redirect_to, code_challenge=None):
        if not email:
            raise CloudLibraryError("email is required")
        redirect_to = self._auth_callback(redirect_to)
        body = {"type": "signup", "email": email}
        if code_challenge is not None:
            if not PKCE_VALUE_RE.fullmatch(str(code_challenge or "")):
                raise CloudLibraryError("account confirmation challenge is invalid")
            body.update({
                "code_challenge": code_challenge,
                "code_challenge_method": "s256",
            })
        path = "/auth/v1/resend?" + urllib.parse.urlencode({"redirect_to": redirect_to})
        self._auth_request(path, body)
        return {"sent": True}

    def refresh(self, refresh_token):
        if not refresh_token:
            raise CloudLibraryError("refresh token is required")
        return self._auth_request("/auth/v1/token?grant_type=refresh_token",
                                  {"refresh_token": refresh_token})

    def auth_providers(self):
        settings = self._auth_get("/auth/v1/settings") or {}
        external = settings.get("external") or {}
        return {provider: bool(external.get(provider))
                for provider in sorted(OAUTH_PROVIDERS)}

    def oauth_url(self, provider, redirect_to, code_challenge):
        provider = str(provider or "").lower()
        if provider not in OAUTH_PROVIDERS:
            raise CloudLibraryError("unsupported social sign-in provider")
        self._auth_callback(redirect_to)
        if not PKCE_VALUE_RE.fullmatch(str(code_challenge or "")):
            raise CloudLibraryError("social sign-in challenge is invalid")
        query = urllib.parse.urlencode({
            "provider": provider,
            "redirect_to": redirect_to,
            "flow_type": "pkce",
            "code_challenge": code_challenge,
            "code_challenge_method": "s256",
        })
        return self.url + "/auth/v1/authorize?" + query

    def user(self, token):
        if not token:
            raise CloudAuthError("sign in to continue")
        return self._json(self._request("GET", "/auth/v1/user", token))

    def has_password(self, token):
        if not token:
            raise CloudAuthError("sign in to continue")
        result = self._json(self._request(
            "POST", "/rest/v1/rpc/current_user_has_password", token, body={}))
        return bool(result)

    def link_identity_url(self, token, provider, redirect_to, code_challenge):
        authorize_url = self.oauth_url(provider, redirect_to, code_challenge)
        query = authorize_url.split("?", 1)[1] + "&skip_http_redirect=true"
        path = "/auth/v1/user/identities/authorize?" + query
        try:
            result = self._json(self._request("GET", path, token)) or {}
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise CloudLibraryError(
                "the identity provider did not return a sign-in URL") from exc
        url = result.get("url")
        if not isinstance(url, str) or not url.startswith("https://"):
            raise CloudLibraryError("the identity provider did not return a sign-in URL")
        return url

    def unlink_identity(self, token, identity_id):
        if not token:
            raise CloudAuthError("sign in to continue")
        if not IDENTITY_ID_RE.fullmatch(str(identity_id or "")):
            raise CloudLibraryError("sign-in connection is invalid")
        path = "/auth/v1/user/identities/" + urllib.parse.quote(
            str(identity_id), safe="")
        return self._json(self._request("DELETE", path, token)) or {}

    def exchange_code(self, auth_code, code_verifier):
        if not auth_code or not PKCE_VALUE_RE.fullmatch(str(code_verifier or "")):
            raise CloudLibraryError("authentication session is incomplete; try again")
        return self._auth_request("/auth/v1/token?grant_type=pkce", {
            "auth_code": auth_code,
            "code_verifier": code_verifier,
        })

    def reauthenticate(self, token):
        if not token:
            raise CloudAuthError("sign in to continue")
        return self._json(self._request(
            "GET", "/auth/v1/reauthenticate", token)) or {"sent": True}

    def update_password(self, token, password, nonce=None, current_password=None):
        if not token:
            raise CloudAuthError("sign in to continue")
        body = {"password": self._password(password)}
        if nonce:
            body["nonce"] = str(nonce).strip()
        if current_password:
            body["current_password"] = current_password
        return self._json(self._request(
            "PUT", "/auth/v1/user", token, body=body)) or {}

    def books(self, token):
        query = urllib.parse.urlencode({
            "select": "id,title,source_language,translation_language,current_version,object_path,size_bytes,updated_at",
            "deleted_at": "is.null", "order": "updated_at.desc",
        })
        return self._json(self._request("GET", "/rest/v1/cloud_books?" + query, token))

    def _object_path(self, subject, book_id, version):
        return "%s/%s/%s.pebook" % (subject, book_id, version)

    def publish(self, token, package):
        subject = jwt_subject(token)
        metadata = package["metadata"]
        book = metadata["book"]
        object_path = self._object_path(subject, book["id"], package["version"])
        encoded = "/".join(urllib.parse.quote(part, safe="") for part in object_path.split("/"))
        with open(package["path"], "rb") as handle:
            self._request("POST", "/storage/v1/object/%s/%s" % (
                urllib.parse.quote(self.bucket, safe=""), encoded), token,
                body=handle.read(), content_type=PACKAGE_MIME,
                headers={"x-upsert": "true"})
        record = {
            "owner_id": subject, "id": book["id"], "title": book["title"],
            "source_language": book.get("source_language", "en"),
            "translation_language": book.get("translation_language", "zh"),
            "current_version": package["version"], "object_path": object_path,
            "size_bytes": package["size_bytes"],
        }
        query = urllib.parse.urlencode({"on_conflict": "owner_id,id"})
        rows = self._json(self._request(
            "POST", "/rest/v1/cloud_books?" + query, token, record,
            headers={"Prefer": "resolution=merge-duplicates,return=representation"}))
        return rows[0] if rows else record

    def download(self, token, cloud_book, destination):
        path = cloud_book.get("object_path", "")
        subject = jwt_subject(token)
        if not path.startswith(subject + "/"):
            raise CloudLibraryError("cloud book path does not belong to this account")
        encoded = "/".join(urllib.parse.quote(part, safe="") for part in path.split("/"))
        payload = self._request("GET", "/storage/v1/object/authenticated/%s/%s" % (
            urllib.parse.quote(self.bucket, safe=""), encoded), token)
        os.makedirs(os.path.dirname(destination), exist_ok=True)
        temporary = destination + ".tmp"
        try:
            with open(temporary, "wb") as handle:
                handle.write(payload)
            os.replace(temporary, destination)
        finally:
            try:
                os.remove(temporary)
            except OSError:
                pass
        return destination

    def book(self, token, book_id):
        query = urllib.parse.urlencode({
            "select": "id,title,source_language,translation_language,current_version,object_path,size_bytes,updated_at",
            "id": "eq." + book_id, "deleted_at": "is.null", "limit": "1",
        })
        rows = self._json(self._request("GET", "/rest/v1/cloud_books?" + query, token))
        if not rows:
            raise CloudLibraryError("cloud book was not found")
        return rows[0]

    def state(self, token, book_id):
        query = urllib.parse.urlencode({
            "select": "state_key,value,updated_at", "book_id": "eq." + book_id,
        })
        rows = self._json(self._request("GET", "/rest/v1/cloud_reader_state?" + query, token))
        return {row["state_key"]: row for row in rows}

    def save_state(self, token, book_id, state_key, value, device_id):
        subject = jwt_subject(token)
        if not re.fullmatch(r"[a-z0-9:_-]{1,160}", state_key or ""):
            raise CloudLibraryError("reader state key is invalid")
        record = {"owner_id": subject, "book_id": book_id, "state_key": state_key,
                  "value": value, "device_id": str(device_id or "")[:120]}
        query = urllib.parse.urlencode({"on_conflict": "owner_id,book_id,state_key"})
        rows = self._json(self._request(
            "POST", "/rest/v1/cloud_reader_state?" + query, token, record,
            headers={"Prefer": "resolution=merge-duplicates,return=representation"}))
        return rows[0] if rows else record
