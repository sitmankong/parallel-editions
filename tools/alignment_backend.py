# -*- coding: utf-8 -*-
"""Alignment execution boundary shared by local and future cloud workers.

The desktop app currently selects the local backend.  This module defines the
versioned request contract and the adapter seam a cloud transport can implement
later without coupling job state, UI, or publication code to one provider.
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from typing import Callable, Mapping, Protocol


CLOUD_JOB_SCHEMA_VERSION = 1
SUPPORTED_BACKENDS = ("local", "cloud")


def file_sha256(path, chunk_size=1024 * 1024):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def cloud_job_manifest(state, paths):
    """Build the provider-neutral manifest sent to a future cloud worker."""
    inputs = {
        "source_epub": state["paths"]["source"],
        "translation_epub": state["paths"]["translation"],
        "structure_profile": paths["profile"],
    }
    return {
        "schema_version": CLOUD_JOB_SCHEMA_VERSION,
        "job_id": state["id"],
        "title": state["title"],
        "language_pair": {
            "source": state.get("source_language", "en"),
            "translation": state.get("translation_language", "zh"),
        },
        "inputs": {
            name: {
                "filename": os.path.basename(path),
                "bytes": os.path.getsize(path),
                "sha256": file_sha256(path),
            }
            for name, path in inputs.items()
        },
        "options": {
            "refine": bool(state.get("alignment", {}).get("refine")),
            "refinement_model": state.get("alignment", {}).get("model"),
        },
        "result": {
            "format": "parallel-editions-alignment-result",
            "schema_version": 1,
        },
    }


class CloudAlignmentTransport(Protocol):
    """Transport contract for a hosted queue/API implementation.

    Implementations own authentication, resumable uploads, polling/websocket
    updates, result verification, retries, and cancellation.  They must install
    a verified result into ``output_dir`` before returning.
    """

    def run(self, manifest: Mapping, files: Mapping[str, str], output_dir: str,
            on_progress: Callable[[dict, str | None], None]) -> Mapping:
        ...


@dataclass(frozen=True)
class CloudAlignmentBackend:
    """Configuration holder for the future hosted alignment adapter."""

    endpoint: str | None = None
    transport: CloudAlignmentTransport | None = None

    def status(self):
        if not self.endpoint:
            reason = "cloud_endpoint_not_configured"
        elif self.transport is None:
            reason = "cloud_transport_not_installed"
        else:
            reason = None
        return {
            "available": reason is None,
            "provider": "cloud",
            "execution": "cloud",
            "reason": reason,
            "endpoint_configured": bool(self.endpoint),
            "contract_schema_version": CLOUD_JOB_SCHEMA_VERSION,
        }

    def run(self, state, paths, output_dir, on_progress):
        if not self.endpoint:
            raise RuntimeError("Cloud Alignment endpoint is not configured")
        if self.transport is None:
            raise RuntimeError("Cloud Alignment transport is not installed")
        files = {
            "source_epub": state["paths"]["source"],
            "translation_epub": state["paths"]["translation"],
            "structure_profile": paths["profile"],
        }
        return self.transport.run(
            cloud_job_manifest(state, paths), files, output_dir, on_progress)
