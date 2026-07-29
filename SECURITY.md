# Security policy

## Supported versions

Security fixes are applied to the latest commit on `main`. Older commits and
feature branches are not supported releases.

## Deployment boundary

Parallel Editions is designed for a trusted user on localhost. The built-in
HTTP server has no authentication, authorization, TLS, rate limiting, or
hardening for hostile EPUB uploads. Keep the default `--host 127.0.0.1`, do not
expose the service to a LAN or the public internet, and import only EPUB files
you trust.

## Reporting a vulnerability

Please report vulnerabilities privately through
[GitHub private vulnerability reporting](https://github.com/sitmankong/parallel-editions/security/advisories/new).
Do not include exploit details, private library contents, device identifiers,
or user-specific paths in a public issue.

Include the affected commit, operating system, reproduction steps, impact, and
any suggested mitigation. You should receive an acknowledgement within seven
days. Please allow time for a fix before public disclosure.
