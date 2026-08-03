# Cloud Content Library

Parallel Editions can publish a finished bilingual edition to a private
Supabase Content Library. Other devices receive the catalog immediately but do
not download book content until the reader chooses **Download**. Downloaded
books remain available offline.

This is content synchronization rather than folder replication:

- original EPUB uploads, alignment logs, reports and model work stay on the
  computer that creates the book;
- a ready book is packaged as an immutable `.pebook` reader artifact;
- the SHA-256 package digest is its version identifier;
- another device verifies that digest before installing the package;
- appearance, reading position, alignment-review decisions and manual alignment
  corrections synchronize as small database records;
- an unavailable cloud never prevents an already-downloaded book from opening.

The current package builder enforces a 48 MiB ceiling so a package remains below
the Supabase Free project's 50 MB object limit. The package can be split into
multiple content objects in a later schema version if image-heavy publications
need it. The current full Dune test publication produces an approximately 17 MB
package.

## Create the Supabase project

1. Create a Supabase project.
2. Open its SQL editor and apply
   `supabase/migrations/20260730101400_cloud_content_library.sql`.
3. Under Authentication, choose the sign-in policy for the library. Email and
   password work with the built-in UI; a real deployment should configure
   custom SMTP before inviting users.
4. Copy the project URL and its publishable key (or legacy `anon` key). Never
   use a `service_role` or secret key in a desktop installation.

The migration creates:

- `cloud_books`, the private catalog and current immutable version;
- `cloud_reader_state`, small last-write-wins state records;
- the private `parallel-editions` Storage bucket;
- Row Level Security policies restricting database rows and object paths to
  `auth.uid()`.

## Configure a development installation

The recommended source-tree setup is a machine-local `.env.local`. Copy the
tracked example, then edit only the project URL and publishable key:

```powershell
Copy-Item .env.example .env.local
```

`.env.local` is ignored by Git. Parallel Editions loads only the three
allowlisted `PARALLEL_EDITIONS_*` cloud settings from it, and existing process
environment variables take precedence. Do not put a service-role key, secret
key, database password or account access token in this file.

For a temporary shell-only configuration, use environment variables instead.

PowerShell:

```powershell
$env:PARALLEL_EDITIONS_SUPABASE_URL = "https://PROJECT.supabase.co"
$env:PARALLEL_EDITIONS_SUPABASE_KEY = "PUBLISHABLE_KEY"
.venv\Scripts\python.exe tools\app.py
```

macOS or Linux:

```bash
export PARALLEL_EDITIONS_SUPABASE_URL="https://PROJECT.supabase.co"
export PARALLEL_EDITIONS_SUPABASE_KEY="PUBLISHABLE_KEY"
.venv/bin/python tools/app.py
```

The equivalent command-line options are `--supabase-url`, `--supabase-key`,
`--cloud-bucket` and `--cloud-cache`. During a release build,
`packaging/stage_assets.py` writes these public values to the staged
`cloud-config.json`; it never copies `.env.local`. An installed app can therefore
connect without asking each reader to configure environment variables. User
access still depends on the short-lived Supabase session and RLS, not on secrecy
of the publishable key.

## Configure Google and Facebook sign-in

The installed desktop app uses a system browser, a loopback callback and PKCE.
In Supabase **Authentication > URL Configuration**, set the Site URL to
`http://127.0.0.1:8765` and add this Redirect URL exactly:

```text
http://127.0.0.1:8765/auth/callback
```

For Google:

1. In Google Auth Platform, configure the consent screen with `openid`, `email`
   and `profile`, then add the initial test users.
2. Create a **Web application** OAuth client.
3. Add this Google Authorized redirect URI exactly:
   `https://PROJECT.supabase.co/auth/v1/callback`.
4. Paste the Google Client ID and Client Secret into Supabase
   **Authentication > Providers > Google**, then enable the provider.

For Facebook:

1. Create a Meta app with the Authentication and Account Creation use case.
2. Enable the `public_profile` and `email` permissions.
3. In Facebook Login settings, add this Valid OAuth Redirect URI exactly:
   `https://PROJECT.supabase.co/auth/v1/callback`.
4. Paste the Facebook App ID and App Secret into Supabase
   **Authentication > Providers > Facebook**, then enable the provider.
5. While the Meta app is in Development mode, only app roles and accepted test
   users can sign in. Complete Meta's live-app requirements before public use.

Provider secrets belong only in Google/Meta and Supabase. They are never placed
in this repository, `.env.local`, the installer or the desktop application.

For GitHub Actions release artifacts, create repository variables named
`PARALLEL_EDITIONS_SUPABASE_URL` and `PARALLEL_EDITIONS_SUPABASE_KEY`, then pass
them to the packaging job. These are public desktop client settings; do not use
a Supabase secret/service-role key.

## Product flow

1. Sign in from **Cloud**.
2. Import, review and align a book on a capable device.
3. From the ready screen or Library, choose **Add to Content Library**.
4. On another signed-in device, the book appears as **In Cloud**.
5. Choose **Download**. The archive is verified, installed into the local
   library and immediately available offline.
6. A newly published content hash appears as **Update available**. The old
   local version remains readable until the replacement finishes.

Authentication sessions live in that local app's browser storage. The Python
Core receives a bearer token for individual cloud requests, forwards it to
Supabase, and never stores a password or service credential. Refresh tokens are
renewed through Supabase Auth when needed.

Manual corrections use the existing `cloud_reader_state` row with the
`alignment-corrections` key. The value is a schema-versioned snapshot of the
local correction ledger, not a replacement reader package. Each corrected
section includes its baseline fingerprint, so another device rejects stale
annotations instead of applying them to a different publication version. When
the cloud row is absent, opening the reader backfills existing local corrections;
when a newer cloud snapshot is present, it is validated in full and installed
atomically before review decisions are restored.

## Free-plan operational notes

The architecture is intentionally usable within a small Free project, but the
cloud must remain a synchronization target rather than the only copy:

- keep local `.pebook` packages and downloaded books;
- export database metadata periodically;
- expect an inactive Free project to require manual resume;
- move to a paid project before promising always-available synchronization.

Syncthing remains supported for existing portable libraries. Do not point both
Syncthing and the Content Library at the same active job directories while
testing migrations; cloud packages and the `cloud-cache` are independent of a
portable Syncthing root.
