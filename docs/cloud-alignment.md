# Cloud Alignment scaffold

Parallel Editions currently selects the `local` alignment backend. EPUB files,
LaBSE inference, job logs, and reader publication therefore remain on the user's
computer. No cloud alignment upload is enabled in this release.

The Core application now exposes a provider-neutral alignment boundary with two
backend names:

- `local`: the current Alignment Engine sidecar and local LaBSE cache;
- `cloud`: an intentionally disabled adapter seam for a future authenticated
  queue and GPU worker.

## Versioned job contract

Before a future upload, Core can construct a schema-versioned manifest containing
the job ID, language pair, alignment options, and the byte size and SHA-256 digest
of each private input. The inputs are the original EPUB, translated EPUB, and
reviewed structure profile. A transport implementation will receive the manifest
and file paths through `CloudAlignmentTransport`.

The transport is responsible for:

1. user authentication and authorization;
2. resumable, encrypted upload of private inputs;
3. queue submission, progress updates, retry, and cancellation;
4. short-lived worker storage and documented deletion/retention;
5. a versioned result archive with digest/signature verification;
6. atomic installation of the finished reader package into Core's data directory.

The cloud service should keep LaBSE in the worker image or a shared regional model
cache. Clients then upload only book-specific inputs and download only results.
Workers may be autoscaled separately from the lightweight API/queue.

## Configuration reserved for development

`--alignment-backend` accepts `local` (default) and `cloud`.
`--alignment-cloud-url` records the future API endpoint. Selecting `cloud` today
reports that the transport is not installed and will not upload any file. This
fail-closed behavior prevents an incomplete integration from leaking book data.

Environment equivalents are `PARALLEL_EDITIONS_ALIGNMENT_BACKEND` and
`PARALLEL_EDITIONS_ALIGNMENT_CLOUD_URL`.
