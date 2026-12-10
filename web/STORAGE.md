# Encrypted voting storage

Poll contents and ballots are encrypted at rest with AES-256-GCM. A 256-bit key
is derived from the high-entropy session-link nonce using HKDF-SHA256 and a
versioned application context. The session nonce is not stored in SQLite; a
domain-separated SHA-256 digest provides its lookup ID. Existing session and QR
links continue to work. Losing all copies of a session link loses its data key.

The encrypted poll payload contains the title, options, requested selection
count, status, single/multiple results, ballot count, creation time, and owner
credential hash. Each ballot is encrypted separately, as is each owner-session
expiry. Browser credential hashes and session lookup hashes are searchable
indexes. Foreign-key relationships, record counts, ciphertext sizes, and
rate-limit buckets/timestamps/counters remain visible operational metadata.

Each write generates a fresh random 96-bit AES-GCM IV, distinct from the link's
session nonce. Authenticated associated data binds ciphertext to its version,
poll, record type, and record identity. Modified ciphertext, wrong keys, and
cross-record swaps fail closed; there is no plaintext fallback. Voting and
result updates remain atomic with session closing and clearing.

This is server-side encryption at rest, not end-to-end encryption. The server
receives the nonce over HTTPS and decrypts only in process memory to display
pages and run the native Cangjie algorithm. Anyone with a voting link knows the
nonce; the independent owner credential still controls private results. A live
server operator, or someone with both a database copy and a session link, is
outside the database-only confidentiality boundary. Application access logging
is disabled, and error messages do not log request paths containing session keys.
Infrastructure-level request logs are controlled by the hosting provider.

## Existing databases

At startup, the application transactionally encrypts legacy polls, ballots and
owner-session expiry values; replaces stored nonces with lookup hashes; and
rewrites nonce-bearing authentication rate-limit keys. Existing ballots, results,
owner credentials, voter cookies and links are preserved. No application-created
plaintext backup is written.

Secure deletion is enabled. After migration, the live database is compacted and
its WAL is checkpointed/truncated to remove obsolete plaintext pages. A migration
failure rolls back before replacing the old tables; an interrupted cleanup is
retried before startup succeeds. SQLite `user_version=1` means encrypted data
awaiting cleanup, and version 2 means completed encrypted storage. An old app
version cannot read the new schema; use a compatible release when rolling back.

Previously created infrastructure backups, snapshots, downloaded database files,
and provider logs are not rewritten or erased by this migration. Clearing a
session deletes its live encrypted records and credentials; it does not modify
those external copies.

Run the full web tests with `python -m pytest tests_web -q` after building the
native runner and setting the platform's Cangjie runtime library path. Encryption
tests additionally inspect raw SQLite/WAL/SHM bytes and exercise old-schema
migration, interrupted cleanup, restart access, ciphertext tampering, and failed
migration recovery.


## Deploying this application

The standalone website repository is connected directly to Railway. Publish
reviewed commits to `main` and compare GitHub, Railway's active deployment and
`/version`, as described in the root README. Use the GitHub source connection
for normal releases; a local `railway up` upload can contain uncommitted code
and does not provide the same GitHub provenance.

Keep the existing `/data` volume and `.railwayignore`; never commit or upload
local databases, virtual environments, caches, credentials or dependency folders.
No encryption keys or extra server secrets need to be configured.
