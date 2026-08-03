# -*- coding: utf-8 -*-
"""Offline tests for the local Library application boundary."""
import io
import http.client
import json
import ntpath
import os
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as app_mod
import pairing
import emit


def epub_bytes():
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
    return output.getvalue()


def structure(side):
    return {
        "metadata": {"title": side.upper()},
        "source": {"sha256": side + "-hash"},
        "sections": [{
            "id": "%s-s%04d" % (side, number), "title": str(number),
            "unit_type": "chapter", "number": number, "part_number": None,
            "char_count": 1000 if side == "en" else 500, "blocks": [],
        } for number in range(1, 4)],
    }


class AppTest(unittest.TestCase):
    def test_reader_can_normalize_vertical_epub_layout_without_rewriting_content(self):
        reader = (Path(__file__).parents[2] / "reader.html").read_text(
            encoding="utf-8")
        self.assertIn('id="pageLayout"', reader)
        self.assertIn("layout:'auto'", reader)
        self.assertIn("writing-mode:horizontal-tb!important", reader)
        self.assertIn("record.sourceWritingMode=sourceWritingMode(doc)", reader)
        self.assertIn("verticalOriginalActive()", reader)

    def test_packaged_user_data_paths_follow_each_operating_system(self):
        self.assertEqual(
            app_mod.user_data_root("Darwin", {}, "/Users/tester"),
            "/Users/tester/Library/Application Support/Parallel Editions")
        self.assertEqual(
            app_mod.user_data_root(
                "Windows", {"LOCALAPPDATA": r"C:\Users\tester\AppData\Local"},
                r"C:\Users\tester"),
            ntpath.join(r"C:\Users\tester\AppData\Local", "Parallel Editions"))
        self.assertEqual(
            app_mod.user_data_root(
                "Linux", {"XDG_DATA_HOME": "/home/tester/.data"}, "/home/tester"),
            "/home/tester/.data/parallel-editions")

    def test_packaged_demo_seed_never_overwrites_existing_reader_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "bundled")
            destination = os.path.join(tmp, "writable")
            os.makedirs(os.path.join(source, "demo"))
            os.makedirs(os.path.join(destination, "demo"))
            Path(source, "manifest.example.json").write_text("bundled", encoding="utf-8")
            Path(source, "demo", "chapter.json").write_text("bundled", encoding="utf-8")
            Path(destination, "demo", "chapter.json").write_text("user", encoding="utf-8")

            app_mod.seed_packaged_reader_data(destination, source)

            self.assertEqual(
                Path(destination, "manifest.example.json").read_text(encoding="utf-8"),
                "bundled")
            self.assertEqual(
                Path(destination, "demo", "chapter.json").read_text(encoding="utf-8"),
                "user")

    def test_explicit_alignment_engine_must_exist(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = os.path.join(tmp, "parallel-editions-aligner")
            Path(engine).touch()
            self.assertEqual(app_mod.alignment_engine_command(engine),
                             [os.path.abspath(engine)])
            self.assertIsNone(app_mod.alignment_engine_command(engine + "-missing"))

    def test_core_only_library_rejects_alignment_with_clear_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = app_mod.LocalLibrary(
                os.path.join(tmp, "jobs"), os.path.join(tmp, "data"),
                alignment_command=None)
            with self.assertRaisesRegex(app_mod.AlignmentUnavailableError,
                                        "not installed"):
                library.run_alignment("any-book")

    def test_alignment_status_rescans_and_reports_engine_model_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            resolver = mock.Mock(return_value=["installed-engine"])
            library = app_mod.LocalLibrary(
                os.path.join(tmp, "jobs"), os.path.join(tmp, "data"),
                alignment_command=None, alignment_resolver=resolver)
            self.assertEqual(library.alignment_status()["reason"],
                             "engine_not_installed")
            capabilities = {
                "schema_version": 1, "engine_version": "0.1.0",
                "backend": "cpu", "model": "sentence-transformers/LaBSE",
                "model_bundled": False, "model_cached": False,
            }
            with mock.patch.object(app_mod, "alignment_engine_capabilities",
                                   return_value=capabilities):
                status = library.alignment_status(refresh=True)
            resolver.assert_called_once_with()
            self.assertTrue(status["available"])
            self.assertFalse(status["model_cached"])
            self.assertEqual(library.alignment_command, ["installed-engine"])

    def test_local_alignment_remains_the_default_backend(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = app_mod.LocalLibrary(
                os.path.join(tmp, "jobs"), os.path.join(tmp, "data"),
                alignment_command=None)

            status = library.alignment_status()

            self.assertEqual(status["provider"], "local")
            self.assertEqual(status["execution"], "local")
            self.assertEqual(status["supported_backends"], ["local", "cloud"])

    def test_cloud_backend_is_an_explicit_non_uploading_scaffold(self):
        with tempfile.TemporaryDirectory() as tmp:
            cloud = app_mod.alignment_backend.CloudAlignmentBackend(
                endpoint="https://align.example.test")
            library = app_mod.LocalLibrary(
                os.path.join(tmp, "jobs"), os.path.join(tmp, "data"),
                alignment_backend_name="cloud", cloud_alignment=cloud)

            status = library.alignment_status()

            self.assertFalse(status["available"])
            self.assertEqual(status["provider"], "cloud")
            self.assertEqual(status["reason"], "cloud_transport_not_installed")
            with self.assertRaisesRegex(app_mod.AlignmentUnavailableError,
                                        "scaffolded"):
                library.run_alignment("any-book")

    def test_cloud_job_manifest_hashes_each_private_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = {}
            for name, content in {
                    "source": b"source epub", "translation": b"translated epub",
                    "profile": b'{"review":{"status":"reviewed"}}'}.items():
                path = os.path.join(tmp, name)
                Path(path).write_bytes(content)
                files[name] = path
            state = {
                "id": "book-id", "title": "Book",
                "source_language": "en", "translation_language": "zh",
                "paths": {"source": files["source"],
                          "translation": files["translation"]},
                "alignment": {"refine": False, "model": None},
            }

            manifest = app_mod.alignment_backend.cloud_job_manifest(
                state, {"profile": files["profile"]})

            self.assertEqual(manifest["schema_version"], 1)
            self.assertEqual(manifest["language_pair"], {
                "source": "en", "translation": "zh"})
            for item in manifest["inputs"].values():
                self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$")

    def test_alignment_sidecar_omits_ollama_unless_explicitly_enabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = {
                "id": "book-id", "title": "Book",
                "paths": {"source": "original.epub", "translation": "translation.epub"},
                "alignment": {"model": None, "refine": False},
            }
            paths = {"work_root": os.path.join(tmp, "work")}
            library = app_mod.LocalLibrary(
                os.path.join(tmp, "jobs"), os.path.join(tmp, "data"),
                calibre="ebook-convert", device="cpu",
                alignment_command=["parallel-editions-aligner"])

            command = library._alignment_process_command(state, paths)

            self.assertEqual(command[0], "parallel-editions-aligner")
            self.assertNotIn("--refine", command)
            self.assertNotIn("--llm-model", command)
            self.assertEqual(command[-4:], ["--calibre", "ebook-convert",
                                            "--device", "cpu"])

            state["alignment"] = {"model": "qwen3.5:4b", "refine": True}
            refined = library._alignment_process_command(state, paths)
            self.assertIn("--refine", refined)
            self.assertEqual(refined[refined.index("--llm-model") + 1], "qwen3.5:4b")

    def test_library_root_derives_portable_data_and_job_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "portable-library")
            args = app_mod.parse_args(["--library-root", root, "--read-only"])

            self.assertEqual(args.library_root, os.path.abspath(root))
            self.assertEqual(args.data_dir, os.path.join(os.path.abspath(root), "data"))
            self.assertEqual(args.job_root, os.path.join(os.path.abspath(root), "jobs"))

    def test_synced_writer_lock_blocks_second_writer_and_releases_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = app_mod.LibraryWriterLock(tmp).acquire()
            try:
                for path in first.paths:
                    self.assertTrue(os.path.exists(path))
                with self.assertRaisesRegex(app_mod.LibraryLockError,
                                            "already writable"):
                    app_mod.LibraryWriterLock(tmp).acquire()
                first.assert_owned()
            finally:
                first.release()

            replacement = app_mod.LibraryWriterLock(tmp).acquire()
            replacement.release()
            for name in ((app_mod.LIBRARY_LOCK_NAME,) +
                         app_mod.LEGACY_LIBRARY_LOCK_NAMES):
                self.assertFalse(os.path.exists(os.path.join(tmp, name)))

    def test_legacy_writer_lock_still_blocks_parallel_editions(self):
        with tempfile.TemporaryDirectory() as tmp:
            legacy_path = os.path.join(
                tmp, app_mod.LEGACY_LIBRARY_LOCK_NAMES[0])
            with open(legacy_path, "w", encoding="utf-8") as handle:
                json.dump({"device": "legacy-device", "pid": 42}, handle)

            with self.assertRaisesRegex(app_mod.LibraryLockError,
                                        "legacy-device"):
                app_mod.LibraryWriterLock(tmp).acquire()

    def test_read_only_library_rejects_mutations(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = os.path.join(tmp, "data")
            os.makedirs(data_dir)
            with open(os.path.join(data_dir, "manifest.json"), "w", encoding="utf-8") as f:
                json.dump({"books": []}, f)
            library = app_mod.LocalLibrary(
                os.path.join(tmp, "jobs"), data_dir, read_only=True)

            with self.assertRaises(app_mod.LibraryReadOnlyError):
                library.create_book(None, None, None, None, None)

    def test_library_lists_books_from_utf8_bom_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = os.path.join(tmp, "data")
            os.makedirs(data_dir)
            manifest = {"books": [{"id": "demo", "title": "Demo", "chapters": []}]}
            with open(os.path.join(data_dir, "manifest.json"), "w",
                      encoding="utf-8-sig") as f:
                json.dump(manifest, f)

            library = app_mod.LocalLibrary(
                os.path.join(tmp, "jobs"), data_dir, read_only=True)

            self.assertEqual(
                [{"id": "demo", "title": "Demo", "status": "ready",
                  "existing": True, "reader_url": "/reader?book=demo"}],
                library.list_books())

    def test_reader_state_falls_back_to_packaged_demo_jobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = os.path.join(tmp, "data")
            local_jobs = os.path.join(tmp, "local-jobs")
            demo_jobs = os.path.join(tmp, "demo-jobs")
            os.makedirs(data_dir)
            os.makedirs(os.path.join(demo_jobs, "demo"))
            with open(os.path.join(data_dir, "manifest.json"), "w", encoding="utf-8") as f:
                json.dump({"books": []}, f)
            demo_state = {"id": "demo", "title": "Demo", "status": "ready"}
            with open(os.path.join(demo_jobs, "demo", "job.json"), "w",
                      encoding="utf-8") as f:
                json.dump(demo_state, f)

            library = app_mod.LocalLibrary(
                local_jobs, data_dir, read_only=True, demo_job_root=demo_jobs)

            state, store = library._reader_state("demo")
            self.assertEqual(demo_state, state)
            self.assertEqual(os.path.abspath(demo_jobs), store.root)

    def test_library_seeds_local_manifest_from_example(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = os.path.join(tmp, "data")
            os.makedirs(data_dir)
            example = {"books": [{"id": "demo", "title": "Demo", "chapters": []}]}
            with open(os.path.join(data_dir, "manifest.example.json"), "w", encoding="utf-8") as f:
                json.dump(example, f)

            library = app_mod.LocalLibrary(os.path.join(tmp, "jobs"), data_dir)

            with open(library.manifest_path, encoding="utf-8") as f:
                self.assertEqual(json.load(f), example)

    def test_atomic_json_retries_transient_windows_replace_denial(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "job.json")
            real_replace = os.replace
            calls = []

            def flaky_replace(source, destination):
                calls.append((source, destination))
                if len(calls) < 3:
                    raise PermissionError(5, "Access is denied", destination)
                return real_replace(source, destination)

            with mock.patch.object(app_mod.os, "replace", side_effect=flaky_replace), \
                    mock.patch.object(app_mod.time, "sleep") as sleep:
                app_mod.atomic_json(path, {"status": "aligning"})

            with open(path, encoding="utf-8") as handle:
                self.assertEqual(json.load(handle), {"status": "aligning"})
            self.assertEqual(len(calls), 3)
            self.assertEqual(sleep.call_count, 2)
            self.assertFalse(list(Path(tmp).glob("*.tmp")))

    def test_progress_parser_tracks_chapters(self):
        progress = app_mod.progress_from_line("── [7/22] SEVEN · 七")
        self.assertEqual(progress["stage"], "Aligning chapter 7 of 22")
        self.assertEqual(progress["current"], 7)
        self.assertGreater(progress["percent"], 30)

    def test_local_environment_loads_only_allowlisted_missing_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, ".env.local")
            Path(path).write_text(
                "# local cloud settings\n"
                "PARALLEL_EDITIONS_SUPABASE_URL=https://example.supabase.co\n"
                "PARALLEL_EDITIONS_SUPABASE_KEY='file-key'\n"
                "PATH=must-not-change\n",
                encoding="utf-8")
            environ = {"PARALLEL_EDITIONS_SUPABASE_KEY": "process-key",
                       "PATH": "original"}

            loaded = app_mod.load_local_environment([path], environ)

            self.assertEqual(loaded, {
                "PARALLEL_EDITIONS_SUPABASE_URL": "https://example.supabase.co"})
            self.assertEqual(environ["PARALLEL_EDITIONS_SUPABASE_KEY"], "process-key")
            self.assertEqual(environ["PATH"], "original")

    def test_packaged_cloud_config_loads_only_public_client_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "cloud-config.json")
            Path(path).write_text(json.dumps({
                "url": "https://example.supabase.co",
                "publishable_key": "sb_publishable_example",
                "bucket": "parallel-editions",
                "service_role": "must-not-load",
            }), encoding="utf-8")
            environ = {"PATH": "original"}

            loaded = app_mod.load_packaged_cloud_config(path, environ)

            self.assertEqual(loaded, {
                "PARALLEL_EDITIONS_SUPABASE_URL": "https://example.supabase.co",
                "PARALLEL_EDITIONS_SUPABASE_KEY": "sb_publishable_example",
                "PARALLEL_EDITIONS_CLOUD_BUCKET": "parallel-editions",
            })
            self.assertNotIn("service_role", environ)
            self.assertEqual(environ["PATH"], "original")

    def test_multipart_parser_separates_fields_and_files(self):
        boundary = "parallel-boundary"
        body = (
            "--%s\r\nContent-Disposition: form-data; name=\"title\"\r\n\r\nBook\r\n"
            "--%s\r\nContent-Disposition: form-data; name=\"source_epub\"; filename=\"a.epub\"\r\n"
            "Content-Type: application/epub+zip\r\n\r\nZIP\r\n--%s--\r\n"
            % (boundary, boundary, boundary)).encode()
        fields, files = app_mod.parse_multipart(
            "multipart/form-data; boundary=%s" % boundary, body)
        self.assertEqual(fields["title"], "Book")
        self.assertEqual(files["source_epub"]["filename"], "a.epub")
        self.assertEqual(files["source_epub"]["data"], b"ZIP")

    def test_create_book_persists_upload_and_job_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = app_mod.LocalLibrary(os.path.join(tmp, "jobs"), os.path.join(tmp, "data"))
            library._start_thread = lambda *args: None
            upload = {"filename": "edition.epub", "data": epub_bytes()}
            created = library.create_book("Test Book", "en", "zh", upload, upload)
            state = library.store.get(created["id"])
            self.assertEqual(state["status"], "importing")
            self.assertTrue(os.path.isfile(state["paths"]["source"]))
            self.assertNotIn("paths", created)

    def test_review_confirmation_transitions_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = app_mod.LocalLibrary(os.path.join(tmp, "jobs"), os.path.join(tmp, "data"))
            book_id = "test-book-12345678"
            state = {
                "schema_version": 1, "id": book_id, "title": "Test Book",
                "status": "awaiting_structure_review", "created_at": app_mod.utc_now(),
                "paths": {"source": "original.epub", "translation": "translation.epub"},
                "progress": {}, "log": [],
            }
            library.store.save(state)
            paths = library._paths(state)
            en, zh = structure("en"), structure("zh")
            app_mod.atomic_json(paths["en_structure"], en)
            app_mod.atomic_json(paths["zh_structure"], zh)
            pairing.write_profile(paths["profile"], pairing.build_profile(en, zh))
            review = {"anchors": [
                {"en": ["en-s0001"], "zh": ["zh-s0001"], "role": "first"},
                {"en": ["en-s0003"], "zh": ["zh-s0003"], "role": "last"},
            ]}
            draft = library.review(book_id, review, confirm=False)
            self.assertEqual(draft["review"]["status"], "draft")
            with open(paths["profile"], encoding="utf-8") as f:
                self.assertEqual(json.load(f)["review"]["status"], "draft")
            profile = library.review(book_id, review, confirm=True)
            self.assertTrue(profile["diagnostics"]["publishable"])
            self.assertEqual(library.store.get(book_id)["status"], "structure_confirmed")

    def test_cancel_job_removes_unfinished_job_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = app_mod.LocalLibrary(os.path.join(tmp, "jobs"), os.path.join(tmp, "data"))
            book_id = "cancel-book-12345678"
            library.store.save({
                "schema_version": 1, "id": book_id, "title": "Cancel Me",
                "status": "awaiting_structure_review", "created_at": app_mod.utc_now(),
                "paths": {"source": "original.epub", "translation": "translation.epub"},
                "progress": {}, "log": [],
            })
            job_dir = library.store.directory(book_id)
            self.assertTrue(os.path.isdir(job_dir))

            self.assertEqual(library.cancel_job(book_id), {"cancelled": book_id})
            self.assertFalse(os.path.exists(job_dir))
            with self.assertRaises(KeyError):
                library.store.get(book_id)

    def test_cancel_job_removes_failed_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = app_mod.LocalLibrary(os.path.join(tmp, "jobs"),
                                           os.path.join(tmp, "data"))
            book_id = "failed-import-12345678"
            library.store.save({
                "schema_version": 1, "id": book_id, "title": "Failed Import",
                "status": "failed", "created_at": app_mod.utc_now(),
                "paths": {"source": "original.epub", "translation": "translation.epub"},
                "progress": {}, "log": [], "error": "ebook-convert was not found",
            })
            self.assertEqual(library.cancel_job(book_id), {"cancelled": book_id})
            self.assertFalse(os.path.exists(library.store.directory(book_id)))

    def test_cancel_job_rejects_ready_book(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = app_mod.LocalLibrary(os.path.join(tmp, "jobs"), os.path.join(tmp, "data"))
            book_id = "ready-book-12345678"
            library.store.save({
                "schema_version": 1, "id": book_id, "title": "Published",
                "status": "ready", "created_at": app_mod.utc_now(),
                "paths": {"source": "original.epub", "translation": "translation.epub"},
                "progress": {}, "log": [],
            })

            with self.assertRaisesRegex(ValueError, "unfinished"):
                library.cancel_job(book_id)
            self.assertTrue(os.path.isdir(library.store.directory(book_id)))

    def test_restart_marks_interrupted_alignment_retryable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "jobs")
            store = app_mod.JobStore(root)
            store.save({"schema_version": 1, "id": "retry-book-12345678",
                        "title": "Retry", "status": "aligning",
                        "created_at": app_mod.utc_now(), "progress": {}, "log": [],
                        "paths": {"source": "a.epub", "translation": "b.epub"}})
            library = app_mod.LocalLibrary(root, os.path.join(tmp, "data"))
            state = library.store.get("retry-book-12345678")
            self.assertEqual(state["status"], "failed")
            self.assertIn("safe to retry", state["error"])

    def test_failed_job_detail_includes_artifacts_needed_by_retry_ui(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "jobs")
            library = app_mod.LocalLibrary(root, os.path.join(tmp, "data"))
            book_id = "failed-book-12345678"
            state = {
                "schema_version": 1, "id": book_id, "title": "Retry Me",
                "status": "failed", "created_at": app_mod.utc_now(),
                "paths": {"source": "a.epub", "translation": "b.epub"},
                "progress": {}, "log": [], "error": "transient failure",
            }
            library.store.save(state)
            paths = library._paths(state)
            en, zh = structure("en"), structure("zh")
            app_mod.atomic_json(paths["en_structure"], en)
            app_mod.atomic_json(paths["zh_structure"], zh)
            review = {"status": "reviewed", "anchors": [
                {"en": ["en-s0001"], "zh": ["zh-s0001"], "role": "first"},
                {"en": ["en-s0003"], "zh": ["zh-s0003"], "role": "last"},
            ]}
            pairing.write_profile(paths["profile"], pairing.build_profile(en, zh, review=review))

            detail = library.detail(book_id)

            self.assertIn("structures", detail)
            self.assertIn("profile", detail)
            self.assertEqual(detail["profile"]["review"]["status"], "reviewed")

    def test_full_publication_keeps_aligned_and_excluded_sections_visible(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, data_dir = os.path.join(tmp, "jobs"), os.path.join(tmp, "data")
            library = app_mod.LocalLibrary(root, data_dir)
            book_id = "full-book-12345678"
            state = {
                "schema_version": 1, "id": book_id, "title": "Full Book",
                "status": "ready", "created_at": app_mod.utc_now(),
                "paths": {"source": "a.epub", "translation": "b.epub"},
                "progress": {}, "log": [],
            }
            library.store.save(state)
            paths = library._paths(state)
            for side in ("en", "zh"):
                os.makedirs(paths[side + "_oeb"], exist_ok=True)
            Path(paths["en_oeb"], "one.xhtml").write_text("<html/>", encoding="utf-8")
            Path(paths["en_oeb"], "extra.xhtml").write_text("<html/>", encoding="utf-8")
            Path(paths["en_oeb"], "plate.svg").write_text("<svg/>", encoding="utf-8")
            Path(paths["zh_oeb"], "one.xhtml").write_text("<html/>", encoding="utf-8")
            Path(paths["zh_oeb"], "extra.xhtml").write_text("<html/>", encoding="utf-8")

            def section_item(side, number, title, href, text):
                return {
                    "id": "%s-s%04d" % (side, number), "title": title,
                    "unit_type": "chapter", "number": number, "part_number": None,
                    "href": href, "source_hrefs": [href], "fragment": "",
                    "char_count": len(text), "heading_blocks": [],
                    "blocks": [{"type": "paragraph", "text": text,
                                "locator": {"href": href, "position": 2}}],
                }

            en = {"metadata": {}, "spine": ["one.xhtml", "extra.xhtml", "plate.svg"],
                  "sections": [section_item("en", 1, "One", "one.xhtml", "Hello."),
                               section_item("en", 2, "Appendix", "extra.xhtml", "Extra.")]}
            zh = {"metadata": {}, "spine": ["one.xhtml", "extra.xhtml"],
                  "sections": [section_item("zh", 1, "One ZH", "one.xhtml", "Ni hao."),
                               section_item("zh", 2, "Afterword", "extra.xhtml", "After.")]}
            app_mod.atomic_json(paths["en_structure"], en)
            app_mod.atomic_json(paths["zh_structure"], zh)
            profile = {
                "pairs": [{"id": "ch01", "en": ["en-s0001"], "zh": ["zh-s0001"]}],
                "diagnostics": {"ignored": {
                    "en": {"excluded": ["en-s0002"], "no_counterpart": [],
                           "outside_body_range": []},
                    "zh": {"excluded": [], "no_counterpart": ["zh-s0002"],
                           "outside_body_range": []},
                }},
            }
            app_mod.atomic_json(paths["profile"], profile)
            emit.write_chapter(book_id, "ch01", {
                "meta": {}, "beads": [{
                    "id": "a0", "conf": "gold", "score": 0.9,
                    "en": "Hello.", "zh": "Ni hao.",
                }],
            }, data_dir)
            emit.upsert_book_manifest(
                book_id, "Full Book", "English", "Chinese",
                [{"id": "ch01", "title": "One", "file": book_id + "/ch01.json"}],
                data_dir)

            publication = library.publication(book_id)
            self.assertEqual([entry["status"] for entry in publication["entries"]],
                             ["aligned", "excluded", "no-counterpart", "unmapped"])
            plate = library.publication_entry(book_id, "en/spine-document-0003")
            self.assertEqual(plate["sides"]["en"]["documents"], ["plate.svg"])
            detail = library.publication_entry(book_id, "pair/ch01")
            self.assertTrue(detail["sides"]["en"]["mapping_complete"])
            self.assertEqual(detail["sides"]["en"]["blocks"][0]["alignment"]["state"],
                             "aligned")
            preview = library.preview_alignment_correction(
                book_id, "pair/ch01", [{"en": "Hello.", "zh": "Ni hao."}],
                detail["effective_fingerprint"])
            self.assertTrue(preview["corrected"])
            self.assertTrue(preview["sides"]["zh"]["mapping_complete"])
            self.assertFalse(library.alignment_document(
                book_id, "pair/ch01")["corrected"])
            self.assertEqual(library.oeb_path(book_id, "en", "one.xhtml"),
                             os.path.join(paths["en_oeb"], "one.xhtml"))
            with self.assertRaises(ValueError):
                library.oeb_path(book_id, "en", "../structure.json")

    def test_low_confidence_reviews_are_validated_and_persisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, data_dir = os.path.join(tmp, "jobs"), os.path.join(tmp, "data")
            library = app_mod.LocalLibrary(root, data_dir)
            book_id = "review-book"
            emit.upsert_book_manifest(
                book_id, "Review Book", "English", "Chinese",
                [{"id": "chapter-1", "title": "Chapter 1",
                  "file": book_id + "/chapter-1.json"}], data_dir)
            emit.write_chapter(book_id, "chapter-1", {
                "meta": {}, "beads": [
                    {"id": "a0", "conf": "loose", "score": 0.42,
                     "en": "A doubtful match.", "zh": "一個可疑的配對。"},
                    {"id": "a1", "conf": "gold", "score": 0.91,
                     "en": "A strong match.", "zh": "一個可靠的配對。"},
                    {"id": "a2", "conf": "loose", "score": 0.1,
                     "en": "A gap.", "zh": ""},
                ],
            }, data_dir)

            initial = library.alignment_reviews(book_id)
            self.assertEqual(initial["counts"], {
                "total": 1, "confirmed": 0, "flagged": 0, "remaining": 1})
            self.assertEqual(initial["items"][0]["entry_id"], "chapter-1")

            saved = library.review_alignment(
                book_id, "chapter-1", "a0", "confirmed")
            self.assertEqual(saved["counts"]["confirmed"], 1)
            restarted = app_mod.LocalLibrary(root, data_dir)
            self.assertEqual(
                restarted.alignment_reviews(book_id)["items"][0]["decision"],
                "confirmed")

            emit.write_chapter(book_id, "chapter-1", {
                "meta": {}, "beads": [{
                    "id": "a0", "conf": "loose", "score": 0.5,
                    "en": "The alignment changed.", "zh": "配對內容已改變。",
                }],
            }, data_dir)
            self.assertIsNone(
                restarted.alignment_reviews(book_id)["items"][0]["decision"])

            cleared = restarted.review_alignment(
                book_id, "chapter-1", "a0", "unreviewed")
            self.assertEqual(cleared["counts"]["remaining"], 1)
            with self.assertRaisesRegex(ValueError, "not a current low-confidence"):
                restarted.review_alignment(
                    book_id, "chapter-1", "a1", "confirmed")
            with self.assertRaisesRegex(ValueError, "decision must be"):
                restarted.review_alignment(
                    book_id, "chapter-1", "a0", "maybe")

    def test_publish_cloud_book_syncs_existing_alignment_reviews(self):
        class Cloud:
            def __init__(self):
                self.saved_state = None
                self.saved_states = []

            def publish(self, token, package):
                self.published = (token, package)
                return {
                    "current_version": "a" * 64,
                    "object_path": "account/review-book/a.pebook",
                    "size_bytes": 123,
                }

            def save_state(self, token, book_id, state_key, value, device_id):
                self.saved_state = (
                    token, book_id, state_key, value, device_id)
                self.saved_states.append(self.saved_state)
                return {"state_key": state_key, "value": value}

        with tempfile.TemporaryDirectory() as tmp:
            root, data_dir = os.path.join(tmp, "jobs"), os.path.join(tmp, "data")
            cloud = Cloud()
            library = app_mod.LocalLibrary(root, data_dir, cloud=cloud)
            book_id = "review-book"
            library.store.save({
                "schema_version": 1, "id": book_id, "title": "Review Book",
                "status": "ready", "created_at": app_mod.utc_now(),
                "progress": {}, "log": [],
            })
            emit.upsert_book_manifest(
                book_id, "Review Book", "English", "Chinese",
                [{"id": "chapter-1", "title": "Chapter 1",
                  "file": book_id + "/chapter-1.json"}], data_dir)
            emit.write_chapter(book_id, "chapter-1", {
                "meta": {}, "beads": [{
                    "id": "a0", "conf": "loose", "score": 0.42,
                    "en": "A doubtful match.", "zh": "一個可疑的配對。",
                }],
            }, data_dir)
            current = library.alignment_document(book_id, "chapter-1")
            library.save_alignment_correction(
                book_id, "chapter-1", [{
                    "en": "A doubtful match.", "zh": "一個可疑的配對。",
                }], current["effective_fingerprint"])
            library.review_alignment(
                book_id, "chapter-1", "a0", "confirmed")
            package = {"path": "/tmp/book.pebook", "version": "a" * 64,
                       "size_bytes": 123, "book": {"id": book_id}}

            with mock.patch.object(library.content_packages, "build",
                                   return_value=package):
                library.publish_cloud_book(book_id, "access-token")

        self.assertEqual(cloud.published, ("access-token", package))
        self.assertEqual([item[2] for item in cloud.saved_states], [
            "alignment-corrections", "alignment-reviews"])
        correction_value = cloud.saved_states[0][3]
        self.assertEqual(correction_value["schema_version"], 1)
        self.assertEqual(correction_value["entries"][0]["entry_id"], "chapter-1")
        token, saved_book, state_key, value, device_id = cloud.saved_state
        self.assertEqual((token, saved_book, state_key, device_id), (
            "access-token", book_id, "alignment-reviews", "publisher"))
        self.assertEqual(value["schema_version"], 1)
        self.assertEqual(value["decisions"], [{
            "entry_id": "chapter-1", "bead_id": "a0",
            "fingerprint": mock.ANY, "decision": "confirmed",
        }])

    def test_reader_backfills_missing_cloud_review_state(self):
        reader = (Path(__file__).parents[2] / "reader.html").read_text(
            encoding="utf-8")
        self.assertIn(
            "if(!remote){if(hasLocalDecisions)saveReviewsToCloud(reviewState);return}",
            reader)
        self.assertIn("const bookId=book.id,timerKey=`${bookId}:${key}`", reader)
        self.assertIn(
            "saveCloudState('alignment-reviews',{schema_version:1,updated_at:updatedAt,decisions},0)",
            reader)

    def test_reader_syncs_manual_alignment_corrections_before_reviews(self):
        reader = (Path(__file__).parents[2] / "reader.html").read_text(
            encoding="utf-8")
        self.assertIn(
            "if(dirty){void saveCorrectionsToCloud(local);return false}",
            reader)
        self.assertIn("ptr:corrections-dirty:${bookId}", reader)
        self.assertIn("/alignment-corrections/sync`,{snapshot:remote.value", reader)
        self.assertIn("expected_local_updated_at:local.updated_at??null", reader)
        self.assertLess(
            reader.index("correctionsChanged=await restoreCloudCorrections(result)"),
            reader.index("await restoreCloudReviews(result)",
                         reader.index("async function restoreCloudState")))
        self.assertIn("Manual alignment sync skipped", reader)

    def test_alignment_corrections_preserve_text_and_replace_review_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, data_dir = os.path.join(tmp, "jobs"), os.path.join(tmp, "data")
            library = app_mod.LocalLibrary(root, data_dir)
            book_id = "correction-book"
            emit.upsert_book_manifest(
                book_id, "Correction Book", "English", "Chinese",
                [{"id": "chapter-1", "title": "Chapter 1",
                  "file": book_id + "/chapter-1.json"}], data_dir)
            emit.write_chapter(book_id, "chapter-1", {
                "meta": {}, "beads": [
                    {"id": "a0", "conf": "loose", "score": 0.2,
                     "en": "First. Second.", "zh": "One. Two."},
                    {"id": "a1", "conf": "gold", "score": 0.9,
                     "en": " End.", "zh": " End."},
                ],
            }, data_dir)

            original = library.alignment_document(book_id, "chapter-1")
            corrected = library.save_alignment_correction(
                book_id, "chapter-1", [
                    {"en": "First.", "zh": "One."},
                    {"en": " Second.", "zh": " Two."},
                    {"en": " End.", "zh": " End."},
                ], original["effective_fingerprint"])
            self.assertTrue(corrected["corrected"])
            self.assertEqual(["manual", "manual", "gold"],
                             [item["conf"] for item in corrected["beads"]])
            self.assertEqual(0, library.alignment_reviews(book_id)["counts"]["total"])

            restarted = app_mod.LocalLibrary(root, data_dir)
            self.assertTrue(restarted.alignment_document(
                book_id, "chapter-1")["corrected"])
            with self.assertRaisesRegex(ValueError, "preserve every character"):
                restarted.save_alignment_correction(
                    book_id, "chapter-1", [{"en": "First.", "zh": "One."}],
                    corrected["effective_fingerprint"])
            reset = restarted.save_alignment_correction(
                book_id, "chapter-1", None,
                corrected["effective_fingerprint"], reset=True)
            self.assertFalse(reset["corrected"])
            self.assertEqual(["a0", "a1"], [item["id"] for item in reset["beads"]])

    def test_alignment_correction_snapshot_round_trips_farewell_example(self):
        english_first = " The others were shouting."
        english_second = (
            " “There is good hunting. You would like the people and though it is "
            "cold it is clear and dry. You could stay with my family. My father is "
            "a famous hunter.”")
        chinese_first = "其他人七嘴八舌爭論：「是個打獵的好地方。"
        chinese_second = (
            "雖說那裡有點冷，但空氣清新乾燥，而且你會喜歡當地人。"
            "你可以去住我家。我爸是個知名的獵人。」")
        baseline = [
            {"id": "a113", "conf": "loose", "score": 0.505,
             "en": english_first, "zh": chinese_first},
            {"id": "a114", "conf": "gold", "score": 0.737,
             "en": english_second, "zh": chinese_second},
        ]

        with tempfile.TemporaryDirectory() as tmp:
            source = app_mod.LocalLibrary(
                os.path.join(tmp, "windows-jobs"), os.path.join(tmp, "windows-data"))
            target = app_mod.LocalLibrary(
                os.path.join(tmp, "mac-jobs"), os.path.join(tmp, "mac-data"))
            for library in (source, target):
                emit.upsert_book_manifest(
                    "farewell", "A Farewell to Arms", "English", "Chinese",
                    [{"id": "book-one", "title": "BOOK ONE",
                      "file": "farewell/book-one.json"}], library.data_dir)
                emit.write_chapter(
                    "farewell", "book-one", {"meta": {}, "beads": baseline},
                    library.data_dir)

            original = source.alignment_document("farewell", "book-one")
            hunting_end = english_second.index(". ") + 1
            source.save_alignment_correction("farewell", "book-one", [
                {"en": english_first + english_second[:hunting_end],
                 "zh": chinese_first},
                {"en": english_second[hunting_end:], "zh": chinese_second},
            ], original["effective_fingerprint"])

            snapshot = source.alignment_corrections("farewell")
            restored = target.replace_alignment_corrections(
                "farewell", app_mod.LocalLibrary._cloud_alignment_correction_value(
                    snapshot), "2026-08-03T12:34:56+00:00", None, True)
            effective = target.alignment_document("farewell", "book-one")

            self.assertEqual(restored["updated_at"], "2026-08-03T12:34:56+00:00")
            self.assertTrue(effective["corrected"])
            self.assertEqual(effective["beads"][0]["en"],
                             " The others were shouting. “There is good hunting.")
            self.assertEqual(effective["beads"][0]["zh"], chinese_first)
            self.assertEqual("".join(item["en"] for item in effective["beads"]),
                             english_first + english_second)
            self.assertEqual("".join(item["zh"] for item in effective["beads"]),
                             chinese_first + chinese_second)

            with self.assertRaisesRegex(ValueError, "changed while cloud"):
                target.replace_alignment_corrections(
                    "farewell", {"schema_version": 1, "entries": []},
                    "2026-08-03T12:35:00Z", None, True)
            target.replace_alignment_corrections(
                "farewell", {"schema_version": 1, "entries": []},
                "2026-08-03T12:35:56Z", restored["updated_at"], True)
            self.assertFalse(target.alignment_document(
                "farewell", "book-one")["corrected"])

    def test_cloud_alignment_correction_rejects_stale_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = app_mod.LocalLibrary(
                os.path.join(tmp, "jobs"), os.path.join(tmp, "data"))
            emit.upsert_book_manifest(
                "stale", "Stale", "English", "Chinese",
                [{"id": "one", "title": "One", "file": "stale/one.json"}],
                library.data_dir)
            emit.write_chapter("stale", "one", {"meta": {}, "beads": [{
                "id": "a0", "conf": "gold", "score": 1,
                "en": "Current text.", "zh": "目前文字。",
            }]}, library.data_dir)
            snapshot = {"schema_version": 1, "entries": [{
                "entry_id": "one", "baseline_fingerprint": "0" * 64,
                "beads": [{"en": "Old text.", "zh": "舊文字。"}],
            }]}

            with self.assertRaisesRegex(ValueError, "publication version"):
                library.replace_alignment_corrections(
                    "stale", snapshot, "2026-08-03T12:34:56+00:00")
            self.assertFalse(library.alignment_document("stale", "one")["corrected"])

    def test_block_annotations_include_exact_bead_ranges(self):
        blocks = [{"type": "paragraph", "text": "First. Second."}]
        beads = [
            {"id": "a0", "conf": "gold", "score": 0.9,
             "en": "First.", "zh": "One."},
            {"id": "a1", "conf": "loose", "score": 0.4,
             "en": " Second.", "zh": " Two."},
        ]
        annotated, complete = app_mod.LocalLibrary._annotate_blocks(
            blocks, beads, "en", "zh")
        self.assertTrue(complete)
        self.assertEqual([
            {"bead": "a0", "start": 0, "end": 6,
             "state": "aligned", "score": 0.9},
            {"bead": "a1", "start": 6, "end": 14,
             "state": "loose", "score": 0.4},
        ], annotated[0]["alignment"]["ranges"])

    def test_manual_beads_with_null_scores_can_share_one_block(self):
        blocks = [{"type": "paragraph", "text": "First. Second."}]
        beads = [
            {"id": "m-one", "conf": "manual", "score": None,
             "en": "First.", "zh": "One."},
            {"id": "m-two", "conf": "manual", "score": None,
             "en": " Second.", "zh": " Two."},
        ]
        annotated, complete = app_mod.LocalLibrary._annotate_blocks(
            blocks, beads, "en", "zh")
        self.assertTrue(complete)
        self.assertIsNone(annotated[0]["alignment"]["score"])
        self.assertEqual(["m-one", "m-two"],
                         [item["bead"] for item in annotated[0]["alignment"]["ranges"]])

    def test_read_only_library_reads_synced_reviews_but_cannot_change_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            library_root = os.path.join(tmp, "portable-library")
            job_root = os.path.join(library_root, "jobs")
            data_dir = os.path.join(library_root, "data")
            writer = app_mod.LocalLibrary(job_root, data_dir)
            book_id = "synced-review"
            emit.upsert_book_manifest(
                book_id, "Synced Review", "English", "Chinese",
                [{"id": "chapter-1", "title": "Chapter 1",
                  "file": book_id + "/chapter-1.json"}], data_dir)
            emit.write_chapter(book_id, "chapter-1", {
                "meta": {}, "beads": [{
                    "id": "a0", "conf": "loose", "score": 0.42,
                    "en": "A doubtful match.", "zh": "A translated match.",
                }],
            }, data_dir)
            writer.review_alignment(
                book_id, "chapter-1", "a0", "confirmed")

            ledger_path = os.path.join(
                library_root, "jobs", ".alignment-reviews", book_id + ".json")
            self.assertTrue(os.path.isfile(ledger_path))
            with open(ledger_path, encoding="utf-8") as handle:
                saved_ledger = json.load(handle)

            reader = app_mod.LocalLibrary(job_root, data_dir, read_only=True)
            review = reader.alignment_reviews(book_id)
            self.assertEqual(review["items"][0]["decision"], "confirmed")
            with self.assertRaises(app_mod.LibraryReadOnlyError):
                reader.review_alignment(
                    book_id, "chapter-1", "a0", "flagged")

            with open(ledger_path, encoding="utf-8") as handle:
                self.assertEqual(json.load(handle), saved_ledger)

    def test_remove_cloud_download_keeps_cloud_catalog_semantics(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, data_dir = os.path.join(tmp, "jobs"), os.path.join(tmp, "data")
            library = app_mod.LocalLibrary(root, data_dir)
            book_id = "downloaded-book"
            library.store.save({
                "schema_version": 1, "id": book_id, "title": "Downloaded",
                "status": "ready", "created_at": app_mod.utc_now(),
                "progress": {}, "log": [],
                "cloud": {"downloaded": True, "version": "a" * 64},
            })
            os.makedirs(os.path.join(data_dir, book_id), exist_ok=True)
            Path(data_dir, book_id, "chapter.json").write_text("{}", encoding="utf-8")
            emit.upsert_book_manifest(
                book_id, "Downloaded", "English", "Chinese",
                [{"id": "chapter", "title": "Chapter",
                  "file": book_id + "/chapter.json"}], data_dir)

            self.assertEqual(library.remove_cloud_download(book_id),
                             {"removed_download": book_id})
            self.assertFalse(os.path.exists(os.path.join(root, book_id)))
            self.assertFalse(os.path.exists(os.path.join(data_dir, book_id)))
            with open(library.manifest_path, encoding="utf-8") as handle:
                self.assertFalse(any(item["id"] == book_id
                                     for item in json.load(handle)["books"]))

    def test_remove_cloud_download_refuses_locally_created_book(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = app_mod.LocalLibrary(
                os.path.join(tmp, "jobs"), os.path.join(tmp, "data"))
            library.store.save({
                "schema_version": 1, "id": "local-book", "title": "Local",
                "status": "ready", "created_at": app_mod.utc_now(),
                "progress": {}, "log": [], "cloud": {"downloaded": False},
            })
            with self.assertRaisesRegex(ValueError, "created locally"):
                library.remove_cloud_download("local-book")

    def test_cloud_account_sanitizes_identities_and_caches_validation(self):
        class Cloud:
            def __init__(self):
                self.calls = 0

            def has_password(self, token):
                return True

            def user(self, token):
                self.calls += 1
                self.assert_token = token
                return {
                    "id": "account-id", "email": "reader@example.com",
                    "created_at": "2026-07-30T10:00:00Z",
                    "last_sign_in_at": "2026-07-31T10:00:00Z",
                    "identities": [{
                        "identity_id": "google-id", "provider": "google",
                        "created_at": "2026-07-30T10:00:00Z",
                        "identity_data": {
                            "email": "reader@gmail.com", "avatar_url": "private",
                        },
                    }],
                }

        with tempfile.TemporaryDirectory() as tmp:
            cloud = Cloud()
            library = app_mod.LocalLibrary(
                os.path.join(tmp, "jobs"), os.path.join(tmp, "data"), cloud=cloud)
            first = library.cloud_account("access-token")
            second = library.cloud_account("access-token")

        self.assertEqual(cloud.calls, 1)
        self.assertEqual(cloud.assert_token, "access-token")
        self.assertEqual(first, second)
        self.assertTrue(first["password_enabled"])
        self.assertEqual(first["identities"], [{
            "id": "google-id", "provider": "google",
            "email": "reader@gmail.com",
            "created_at": "2026-07-30T10:00:00Z",
            "last_sign_in_at": None,
        }])
        self.assertNotIn("avatar_url", first["identities"][0])

    def test_password_update_invalidates_the_cached_account(self):
        class Cloud:
            def __init__(self):
                self.calls = 0
                self.password_args = None

            def has_password(self, token):
                return self.calls > 1

            def user(self, token):
                self.calls += 1
                provider = "google" if self.calls == 1 else "email"
                return {
                    "id": "account-id", "email": "reader@example.com",
                    "identities": [{
                        "identity_id": provider + "-id", "provider": provider,
                        "identity_data": {"email": "reader@example.com"},
                    }],
                }

            def update_password(self, token, password, nonce=None,
                                current_password=None):
                self.password_args = (token, password, nonce, current_password)
                return {"id": "account-id"}

        with tempfile.TemporaryDirectory() as tmp:
            cloud = Cloud()
            library = app_mod.LocalLibrary(
                os.path.join(tmp, "jobs"), os.path.join(tmp, "data"), cloud=cloud)
            self.assertEqual(library.cloud_account(
                "access-token")["identities"][0]["provider"], "google")
            updated = library.update_cloud_password(
                "access-token", "new-password", nonce="123456",
                current_password="old-password")

        self.assertEqual(cloud.calls, 2)
        self.assertEqual(cloud.password_args, (
            "access-token", "new-password", "123456", "old-password"))
        self.assertEqual(updated["identities"][0]["provider"], "email")

    def test_unlink_identity_requires_another_linked_identity(self):
        class Cloud:
            def __init__(self):
                self.unlinked = []

            def user(self, token):
                return {"id": "account-id", "email": "reader@example.com",
                        "identities": [{
                            "identity_id": "12345678-1234-4234-9234-123456789abc",
                            "provider": "google", "identity_data": {},
                        }]}

            def has_password(self, token):
                return True

            def unlink_identity(self, token, identity_id):
                self.unlinked.append((token, identity_id))

        with tempfile.TemporaryDirectory() as tmp:
            cloud = Cloud()
            library = app_mod.LocalLibrary(
                os.path.join(tmp, "jobs"), os.path.join(tmp, "data"), cloud=cloud)
            with self.assertRaises(app_mod.cloud_library.CloudLibraryError) as raised:
                library.unlink_cloud_identity(
                    "access-token", "12345678-1234-4234-9234-123456789abc")

        self.assertEqual(raised.exception.code, "single_identity_not_deletable")
        self.assertEqual(cloud.unlinked, [])

    def test_http_password_lifecycle_routes_public_and_protected_calls(self):
        class Cloud:
            def __init__(self):
                self.calls = []
                self.identities = [{
                    "identity_id": "12345678-1234-4234-9234-123456789abc",
                    "provider": "google", "identity_data": {
                        "email": "reader@gmail.com"},
                }, {
                    "identity_id": "87654321-4321-4321-8321-cba987654321",
                    "provider": "facebook", "identity_data": {
                        "email": "reader@example.com"},
                }]

            def has_password(self, token):
                return True

            def request_password_reset(self, email, redirect_to, challenge):
                self.calls.append(("recover", email, redirect_to, challenge))
                return {"sent": True}

            def resend_signup(self, email, redirect_to, challenge):
                self.calls.append(("resend", email, redirect_to, challenge))
                return {"sent": True}

            def user(self, token):
                if token != "valid-token":
                    raise app_mod.cloud_library.CloudAuthError("sign in to continue")
                return {"id": "account-id", "email": "reader@example.com",
                        "identities": self.identities}

            def update_password(self, token, password, nonce=None,
                                current_password=None):
                if password == "needs-code":
                    raise app_mod.cloud_library.CloudLibraryError(
                        "Password update requires reauthentication",
                        "reauthentication_needed")
                self.calls.append(("update", token, password, nonce,
                                   current_password))
                return {"id": "account-id"}

            def reauthenticate(self, token):
                self.calls.append(("reauthenticate", token))
                return {"sent": True}

            def unlink_identity(self, token, identity_id):
                self.calls.append(("unlink", token, identity_id))
                self.identities = [identity for identity in self.identities
                                   if identity["identity_id"] != identity_id]
                return {"id": "account-id"}

        with tempfile.TemporaryDirectory() as tmp:
            cloud = Cloud()
            library = app_mod.LocalLibrary(
                os.path.join(tmp, "jobs"), os.path.join(tmp, "data"), cloud=cloud)
            server = app_mod.ThreadingHTTPServer(
                ("127.0.0.1", 0), app_mod.make_handler(library))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                connection = http.client.HTTPConnection(
                    "127.0.0.1", server.server_address[1], timeout=5)

                def post(path, body, token=None):
                    headers = {"Content-Type": "application/json"}
                    if token:
                        headers["Authorization"] = "Bearer " + token
                    connection.request("POST", path, json.dumps(body), headers)
                    response = connection.getresponse()
                    payload = json.loads(response.read())
                    return response.status, payload

                def delete(path, token=None):
                    headers = {}
                    if token:
                        headers["Authorization"] = "Bearer " + token
                    connection.request("DELETE", path, headers=headers)
                    response = connection.getresponse()
                    payload = json.loads(response.read())
                    return response.status, payload

                challenge = "c" * 43
                status, payload = post(
                    "/api/cloud/auth/request-password-reset",
                    {"email": "reader@example.com", "code_challenge": challenge})
                self.assertEqual((status, payload), (200, {"sent": True}))
                status, payload = post(
                    "/api/cloud/auth/resend-signup",
                    {"email": "reader@example.com", "code_challenge": challenge})
                self.assertEqual((status, payload), (200, {"sent": True}))
                status, _ = post(
                    "/api/cloud/auth/update-password", {"password": "new-password"})
                self.assertEqual(status, 401)
                status, payload = post(
                    "/api/cloud/auth/update-password",
                    {"password": "new-password", "nonce": "123456"}, "valid-token")
                self.assertEqual(status, 200)
                self.assertEqual(payload["account"]["id"], "account-id")
                status, payload = post(
                    "/api/cloud/auth/update-password",
                    {"password": "needs-code"}, "valid-token")
                self.assertEqual(status, 400)
                self.assertEqual(payload["code"], "reauthentication_needed")
                status, payload = post(
                    "/api/cloud/auth/reauthenticate", {}, "valid-token")
                self.assertEqual((status, payload), (200, {"sent": True}))
                identity_id = "87654321-4321-4321-8321-cba987654321"
                status, payload = delete(
                    "/api/cloud/auth/identities/" + identity_id, "valid-token")
                self.assertEqual(status, 200)
                self.assertEqual(len(payload["account"]["identities"]), 1)
                connection.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

        callback = "http://127.0.0.1:%d/auth/callback" % server.server_address[1]
        self.assertIn(("recover", "reader@example.com", callback, challenge),
                      cloud.calls)
        self.assertIn(("resend", "reader@example.com", callback, challenge),
                      cloud.calls)
        self.assertIn(("update", "valid-token", "new-password", "123456", None),
                      cloud.calls)
        self.assertIn(("reauthenticate", "valid-token"), cloud.calls)
        self.assertIn(("unlink", "valid-token",
                       "87654321-4321-4321-8321-cba987654321"), cloud.calls)

    def test_http_handler_requires_login_for_library_and_reader(self):
        class Cloud:
            def has_password(self, token):
                return False

            def user(self, token):
                if token != "valid-token":
                    raise app_mod.cloud_library.CloudAuthError("sign in to continue")
                return {"id": "account-id", "email": "reader@example.com",
                        "identities": []}

            def auth_providers(self):
                return {"google": True, "facebook": False}

        with tempfile.TemporaryDirectory() as tmp:
            library = app_mod.LocalLibrary(
                os.path.join(tmp, "jobs"), os.path.join(tmp, "data"), cloud=Cloud())
            server = app_mod.ThreadingHTTPServer(
                ("127.0.0.1", 0), app_mod.make_handler(library))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                connection = http.client.HTTPConnection(
                    "127.0.0.1", server.server_address[1], timeout=5)
                connection.request("GET", "/api/config")
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                response.read()
                connection.request("GET", "/api/books")
                response = connection.getresponse()
                self.assertEqual(response.status, 401)
                response.read()
                connection.request("GET", "/reader")
                response = connection.getresponse()
                self.assertEqual(response.status, 401)
                response.read()
                connection.request("GET", "/api/account", headers={
                    "Authorization": "Bearer valid-token",
                })
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                self.assertIn("pe_access=valid-token", response.getheader("Set-Cookie"))
                self.assertEqual(json.loads(response.read())["account"]["id"],
                                 "account-id")
                connection.request("GET", "/reader", headers={
                    "Cookie": "pe_access=valid-token",
                })
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                response.read()
                connection.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
