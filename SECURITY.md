# Security

Security posture for the current self-hosted application.

## Current safeguards
- Passwords hashed with bcrypt. API tokens are random, returned once, stored only as SHA-256.
- Secrets come from env; `.env`, `app-data/`, databases and `music/` are git-ignored.
- The API music library mount is read-only. The optional writer has a separate network and writable music mount; write operations are disabled by default and require explicit controls.
- Containers run as a non-root user; no privileged mode, no Docker socket mount.
- CORS restricted to configured origins.
- Folder linking and song removal require an authenticated admin. Folder links are limited to directories already visible beneath the configured music root.

## Untrusted inputs
Filenames, embedded tags, AI responses and external music-DB responses are treated as untrusted.
The LLM never has shell/filesystem access or the ability to modify files — only deterministic
application code performs approved filesystem modifications.

## Remaining work
Request rate limiting and comprehensive audit logging are not implemented. Review external AI provider URLs and deployment network access before enabling cloud features.

## Reporting
Report vulnerabilities privately to the repository owner. Do not open public issues for security bugs.
