# -*- coding: utf-8 -*-
import base64
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

import cloud_library


def atomic_json(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(value, handle)


class ContentPackageTests(unittest.TestCase):
    def make_publication(self, root, book_id="cloud-book-12345678"):
        jobs = os.path.join(root, "jobs")
        data = os.path.join(root, "data")
        pipeline = os.path.join(jobs, book_id, "pipeline", book_id)
        for side in ("en", "zh"):
            Path(pipeline, side, "oeb").mkdir(parents=True, exist_ok=True)
            Path(pipeline, side, "structure.json").write_text(
                json.dumps({"metadata": {}, "spine": ["chapter.xhtml"], "sections": []}),
                encoding="utf-8")
            Path(pipeline, side, "oeb", "chapter.xhtml").write_text(
                "<html><body>%s</body></html>" % side, encoding="utf-8")
        Path(pipeline, "structure-profile.json").write_text(
            json.dumps({"pairs": [], "diagnostics": {}}), encoding="utf-8")
        Path(data, book_id).mkdir(parents=True, exist_ok=True)
        Path(data, book_id, "chapter.json").write_text(
            json.dumps({"beads": []}), encoding="utf-8")
        uploads = Path(jobs, book_id, "uploads")
        uploads.mkdir(parents=True)
        Path(uploads, "original.epub").write_bytes(b"private source")
        state = {
            "id": book_id, "title": "Cloud Book", "status": "ready",
            "source_language": "en", "translation_language": "zh",
            "created_at": "2026-07-30T00:00:00+00:00",
        }
        manifest_book = {
            "id": book_id, "title": "Cloud Book",
            "left": {"lang": "en", "label": "English"},
            "right": {"lang": "zh", "label": "Chinese"},
            "chapters": [{"id": "chapter", "title": "Chapter",
                          "file": book_id + "/chapter.json"}],
        }
        return jobs, data, state, manifest_book

    def test_build_is_deterministic_and_excludes_private_work(self):
        with tempfile.TemporaryDirectory() as root:
            jobs, data, state, manifest = self.make_publication(root)
            packages = cloud_library.ContentPackage(
                jobs, data, os.path.join(root, "cache"))
            first = packages.build(state, manifest)
            second = packages.build(state, manifest)
            self.assertEqual(first["version"], second["version"])
            self.assertEqual(first["path"], second["path"])
            with zipfile.ZipFile(first["path"]) as archive:
                names = archive.namelist()
            self.assertIn("reader/chapter.json", names)
            self.assertIn("publication/en/oeb/chapter.xhtml", names)
            self.assertFalse(any("uploads" in name for name in names))
            self.assertFalse(any("report.json" in name for name in names))

    def test_install_recreates_an_offline_reader_without_source_epubs(self):
        with tempfile.TemporaryDirectory() as root:
            jobs, data, state, manifest = self.make_publication(root)
            package = cloud_library.ContentPackage(
                jobs, data, os.path.join(root, "cache")).build(state, manifest)
            target_jobs = os.path.join(root, "device-two", "jobs")
            target_data = os.path.join(root, "device-two", "data")
            target = cloud_library.ContentPackage(
                target_jobs, target_data, os.path.join(root, "device-two", "cache"))
            metadata = target.install(package["path"], package["version"], atomic_json)
            book_id = state["id"]
            self.assertEqual(metadata["book"]["id"], book_id)
            self.assertTrue(os.path.isfile(os.path.join(
                target_jobs, book_id, "pipeline", book_id, "en", "oeb", "chapter.xhtml")))
            self.assertTrue(os.path.isfile(os.path.join(target_data, book_id, "chapter.json")))
            self.assertFalse(os.path.exists(os.path.join(target_jobs, book_id, "uploads")))
            with open(os.path.join(target_jobs, book_id, "job.json"), encoding="utf-8") as handle:
                self.assertTrue(json.load(handle)["cloud"]["downloaded"])

    def test_install_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as root:
            package = os.path.join(root, "unsafe.pebook")
            with zipfile.ZipFile(package, "w") as archive:
                archive.writestr("../outside", "bad")
                archive.writestr("metadata.json", json.dumps({
                    "schema_version": 1, "book": {"id": "safe-book"}}))
            with self.assertRaisesRegex(cloud_library.CloudLibraryError, "unsafe path"):
                cloud_library.ContentPackage.inspect(package)

    def test_failed_two_tree_update_restores_previous_job(self):
        with tempfile.TemporaryDirectory() as root:
            jobs, data, state, manifest = self.make_publication(root)
            package = cloud_library.ContentPackage(
                jobs, data, os.path.join(root, "cache")).build(state, manifest)
            target_jobs = os.path.join(root, "device-two", "jobs")
            target_data = os.path.join(root, "device-two", "data")
            target = cloud_library.ContentPackage(
                target_jobs, target_data, os.path.join(root, "device-two", "cache"))
            target.install(package["path"], package["version"], atomic_json)
            job_path = os.path.join(target_jobs, state["id"], "job.json")
            with open(job_path, encoding="utf-8") as handle:
                previous = json.load(handle)
            previous["cloud"]["version"] = "b" * 64
            atomic_json(job_path, previous)
            calls = []

            def fail_data_swap(staging, destination):
                calls.append(destination)
                if len(calls) == 2:
                    raise OSError("simulated data swap failure")
                return cloud_library.ContentPackage._swap_tree(staging, destination)

            with mock.patch.object(target, "_swap_tree", side_effect=fail_data_swap):
                with self.assertRaisesRegex(OSError, "simulated"):
                    target.install(package["path"], package["version"], atomic_json)
            with open(job_path, encoding="utf-8") as handle:
                self.assertEqual(json.load(handle)["cloud"]["version"], "b" * 64)

    def test_free_tier_limit_is_checked_after_compression(self):
        with tempfile.TemporaryDirectory() as root:
            jobs, data, state, manifest = self.make_publication(root)
            packages = cloud_library.ContentPackage(
                jobs, data, os.path.join(root, "cache"), max_bytes=100)
            with self.assertRaisesRegex(cloud_library.CloudLibraryError, "object limit"):
                packages.build(state, manifest)


class CloudIdentityTests(unittest.TestCase):
    def test_jwt_subject_is_used_only_as_a_safe_object_prefix(self):
        payload = base64.urlsafe_b64encode(json.dumps(
            {"sub": "12345678-abcd-4321-abcd-123456789abc"}).encode()).decode().rstrip("=")
        token = "header.%s.signature" % payload
        self.assertEqual(cloud_library.jwt_subject(token),
                         "12345678-abcd-4321-abcd-123456789abc")

    def test_invalid_jwt_is_rejected(self):
        with self.assertRaises(cloud_library.CloudLibraryError):
            cloud_library.jwt_subject("not-a-token")

    def test_catalog_request_forwards_only_the_user_session_and_public_key(self):
        class Response(io.BytesIO):
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        captured = []

        def open_request(request, timeout):
            captured.append((request, timeout))
            return Response(b'[{"id":"cloud-book","title":"Cloud Book"}]')

        client = cloud_library.SupabaseContentLibrary(
            "https://project.supabase.co", "public-key")
        with mock.patch.object(cloud_library.urllib.request, "urlopen",
                               side_effect=open_request):
            books = client.books("user-access-token")
        self.assertEqual(books[0]["id"], "cloud-book")
        request, timeout = captured[0]
        self.assertIn("/rest/v1/cloud_books?", request.full_url)
        self.assertEqual(request.get_header("Apikey"), "public-key")
        self.assertEqual(request.get_header("Authorization"),
                         "Bearer user-access-token")
        self.assertEqual(timeout, 60)

    def test_social_oauth_uses_pkce_and_a_loopback_callback(self):
        challenge = "a" * 43
        client = cloud_library.SupabaseContentLibrary(
            "https://project.supabase.co", "public-key")
        url = client.oauth_url(
            "google", "http://127.0.0.1:8765/auth/callback", challenge)
        parsed = cloud_library.urllib.parse.urlparse(url)
        query = cloud_library.urllib.parse.parse_qs(parsed.query)
        self.assertEqual(parsed.path, "/auth/v1/authorize")
        self.assertEqual(query["provider"], ["google"])
        self.assertEqual(query["flow_type"], ["pkce"])
        self.assertEqual(query["code_challenge"], [challenge])
        self.assertEqual(query["redirect_to"],
                         ["http://127.0.0.1:8765/auth/callback"])

    def test_social_oauth_rejects_external_callbacks(self):
        client = cloud_library.SupabaseContentLibrary(
            "https://project.supabase.co", "public-key")
        with self.assertRaisesRegex(cloud_library.CloudLibraryError, "local app"):
            client.oauth_url("google", "https://attacker.example/callback", "a" * 43)

    def test_pkce_exchange_posts_the_code_and_verifier(self):
        class Response(io.BytesIO):
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        captured = []

        def open_request(request, timeout):
            captured.append(request)
            return Response(b'{"access_token":"session-token"}')

        client = cloud_library.SupabaseContentLibrary(
            "https://project.supabase.co", "public-key")
        verifier = "v" * 64
        with mock.patch.object(cloud_library.urllib.request, "urlopen",
                               side_effect=open_request):
            result = client.exchange_code("auth-code", verifier)
        self.assertEqual(result["access_token"], "session-token")
        self.assertIn("grant_type=pkce", captured[0].full_url)
        self.assertEqual(json.loads(captured[0].data), {
            "auth_code": "auth-code", "code_verifier": verifier})

    def test_signup_and_recovery_use_pkce_loopback_callbacks(self):
        class Response(io.BytesIO):
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        captured = []

        def open_request(request, timeout):
            captured.append(request)
            return Response(b'{}')

        client = cloud_library.SupabaseContentLibrary(
            "https://project.supabase.co", "public-key")
        callback = "http://127.0.0.1:8765/auth/callback"
        challenge = "p" * 43
        with mock.patch.object(cloud_library.urllib.request, "urlopen",
                               side_effect=open_request):
            client.sign_up("reader@example.com", "long-password", callback, challenge)
            result = client.request_password_reset(
                "reader@example.com", callback, challenge)

        signup_url = cloud_library.urllib.parse.urlparse(captured[0].full_url)
        recover_url = cloud_library.urllib.parse.urlparse(captured[1].full_url)
        self.assertEqual(signup_url.path, "/auth/v1/signup")
        self.assertEqual(recover_url.path, "/auth/v1/recover")
        self.assertEqual(cloud_library.urllib.parse.parse_qs(
            signup_url.query)["redirect_to"], [callback])
        self.assertEqual(json.loads(captured[0].data), {
            "email": "reader@example.com", "password": "long-password",
            "code_challenge": challenge, "code_challenge_method": "s256",
        })
        self.assertEqual(json.loads(captured[1].data), {
            "email": "reader@example.com", "code_challenge": challenge,
            "code_challenge_method": "s256",
        })
        self.assertEqual(result, {"sent": True})

    def test_resend_signup_preserves_the_confirmation_challenge(self):
        class Response(io.BytesIO):
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        captured = []
        client = cloud_library.SupabaseContentLibrary(
            "https://project.supabase.co", "public-key")
        with mock.patch.object(cloud_library.urllib.request, "urlopen",
                               side_effect=lambda request, timeout: (
                                   captured.append(request) or Response(b'{}'))):
            result = client.resend_signup(
                "reader@example.com", "http://localhost:8765/auth/callback", "r" * 43)

        self.assertEqual(result, {"sent": True})
        self.assertEqual(json.loads(captured[0].data), {
            "type": "signup", "email": "reader@example.com",
            "code_challenge": "r" * 43, "code_challenge_method": "s256",
        })
        self.assertIn("redirect_to=", captured[0].full_url)

    def test_password_update_and_reauthentication_use_the_user_session(self):
        class Response(io.BytesIO):
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        captured = []

        def open_request(request, timeout):
            captured.append(request)
            return Response(b'{"id":"account-id"}')

        client = cloud_library.SupabaseContentLibrary(
            "https://project.supabase.co", "public-key")
        with mock.patch.object(cloud_library.urllib.request, "urlopen",
                               side_effect=open_request):
            client.reauthenticate("user-access-token")
            client.update_password(
                "user-access-token", "new-password", nonce="123456",
                current_password="old-password")

        self.assertEqual(captured[0].method, "GET")
        self.assertEqual(captured[0].full_url,
                         "https://project.supabase.co/auth/v1/reauthenticate")
        self.assertEqual(captured[1].method, "PUT")
        self.assertEqual(captured[1].full_url,
                         "https://project.supabase.co/auth/v1/user")
        self.assertEqual(captured[1].get_header("Authorization"),
                         "Bearer user-access-token")
        self.assertEqual(json.loads(captured[1].data), {
            "password": "new-password", "nonce": "123456",
            "current_password": "old-password",
        })

    def test_user_lookup_validates_the_access_token(self):
        class Response(io.BytesIO):
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        captured = []

        def open_request(request, timeout):
            captured.append(request)
            return Response(b'{"id":"user-id","email":"reader@example.com"}')

        client = cloud_library.SupabaseContentLibrary(
            "https://project.supabase.co", "public-key")
        with mock.patch.object(cloud_library.urllib.request, "urlopen",
                               side_effect=open_request):
            user = client.user("user-access-token")
        self.assertEqual(user["id"], "user-id")
        self.assertEqual(captured[0].method, "GET")
        self.assertEqual(captured[0].full_url,
                         "https://project.supabase.co/auth/v1/user")
        self.assertEqual(captured[0].get_header("Authorization"),
                         "Bearer user-access-token")

    def test_password_status_rpc_returns_only_a_boolean_for_the_current_user(self):
        class Response(io.BytesIO):
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        captured = []

        def open_request(request, timeout):
            captured.append(request)
            return Response(b'true')

        client = cloud_library.SupabaseContentLibrary(
            "https://project.supabase.co", "public-key")
        with mock.patch.object(cloud_library.urllib.request, "urlopen",
                               side_effect=open_request):
            enabled = client.has_password("user-access-token")

        self.assertTrue(enabled)
        self.assertEqual(captured[0].method, "POST")
        self.assertEqual(captured[0].full_url,
                         "https://project.supabase.co/rest/v1/rpc/current_user_has_password")
        self.assertEqual(captured[0].get_header("Authorization"),
                         "Bearer user-access-token")
        self.assertEqual(json.loads(captured[0].data), {})

    def test_password_update_preserves_supabase_error_code_for_conditional_ui(self):
        response = io.BytesIO(json.dumps({
            "code": "reauthentication_needed",
            "message": "Password update requires reauthentication",
        }).encode("utf-8"))
        error = cloud_library.urllib.error.HTTPError(
            "https://project.supabase.co/auth/v1/user", 400, "Bad Request", {}, response)
        client = cloud_library.SupabaseContentLibrary(
            "https://project.supabase.co", "public-key")

        with mock.patch.object(cloud_library.urllib.request, "urlopen",
                               side_effect=error):
            with self.assertRaises(cloud_library.CloudLibraryError) as raised:
                client.update_password("user-access-token", "new-password")

        self.assertEqual(raised.exception.code, "reauthentication_needed")
        self.assertIn("requires reauthentication", str(raised.exception))

    def test_link_identity_requests_a_provider_url_as_the_current_user(self):
        class Response(io.BytesIO):
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        captured = []

        def open_request(request, timeout):
            captured.append(request)
            return Response(b'{"url":"https://accounts.google.com/oauth"}')

        client = cloud_library.SupabaseContentLibrary(
            "https://project.supabase.co", "public-key")
        challenge = "c" * 43
        with mock.patch.object(cloud_library.urllib.request, "urlopen",
                               side_effect=open_request):
            url = client.link_identity_url(
                "user-access-token", "google",
                "http://127.0.0.1:8765/auth/callback", challenge)
        self.assertEqual(url, "https://accounts.google.com/oauth")
        request = captured[0]
        parsed = cloud_library.urllib.parse.urlparse(request.full_url)
        query = cloud_library.urllib.parse.parse_qs(parsed.query)
        self.assertEqual(parsed.path, "/auth/v1/user/identities/authorize")
        self.assertEqual(query["provider"], ["google"])
        self.assertEqual(query["flow_type"], ["pkce"])
        self.assertEqual(query["skip_http_redirect"], ["true"])
        self.assertEqual(request.get_header("Authorization"),
                         "Bearer user-access-token")

    def test_unlink_identity_deletes_only_the_selected_user_identity(self):
        class Response(io.BytesIO):
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        captured = []

        def open_request(request, timeout):
            captured.append(request)
            return Response(b'{"id":"account-id"}')

        identity_id = "12345678-1234-4234-9234-123456789abc"
        client = cloud_library.SupabaseContentLibrary(
            "https://project.supabase.co", "public-key")
        with mock.patch.object(cloud_library.urllib.request, "urlopen",
                               side_effect=open_request):
            client.unlink_identity("user-access-token", identity_id)

        self.assertEqual(captured[0].method, "DELETE")
        self.assertEqual(captured[0].full_url,
                         "https://project.supabase.co/auth/v1/user/identities/" + identity_id)
        self.assertEqual(captured[0].get_header("Authorization"),
                         "Bearer user-access-token")

    def test_unlink_identity_rejects_an_invalid_identity_identifier(self):
        client = cloud_library.SupabaseContentLibrary(
            "https://project.supabase.co", "public-key")
        with self.assertRaisesRegex(cloud_library.CloudLibraryError, "invalid"):
            client.unlink_identity("user-access-token", "../../users")

    def test_link_identity_rejects_a_non_json_provider_response(self):
        class Response(io.BytesIO):
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        client = cloud_library.SupabaseContentLibrary(
            "https://project.supabase.co", "public-key")
        with mock.patch.object(cloud_library.urllib.request, "urlopen",
                               return_value=Response(b"<html>provider</html>")):
            with self.assertRaisesRegex(
                    cloud_library.CloudLibraryError,
                    "identity provider did not return a sign-in URL"):
                client.link_identity_url(
                    "user-access-token", "facebook",
                    "http://127.0.0.1:8765/auth/callback", "c" * 43)


if __name__ == "__main__":
    unittest.main()
