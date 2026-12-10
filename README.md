# CJR voting website

A private ranked-choice voting website using the CJR-generated Cangjie algorithm.
The operational semantics, algorithm and Lean proofs live separately in
[danghica/cjr-minus](https://github.com/danghica/cjr-minus/tree/542fe40631735212dbd9684cb46065222e2032ce/voting).
`CJR_SOURCE.json` pins the exact generated source and SHA-256 copied into this
application; the Docker build checks the Cangjie SDK download checksum.

Live application: https://voting-production-cfb66b55.up.railway.app

## Reviewing the deployed version

1. Inspect this public repository and obtain Viewer access to the Railway project
   `ranked-choice-voting`. No deployment permission or environment-variable access
   is needed for review.
2. Inspect the active successful deployment of service `voting`, production
   environment. Its source must be `danghica/cjr-voting-web`, branch `main`, with
   the Git commit under review. Check the active deployment, not merely the
   latest attempted deployment or current branch head.
3. Open https://voting-production-cfb66b55.up.railway.app/version. Compare its
   `commit` and `deployment_id` with Railway, and follow `commit_url` to the exact
   source. `algorithm_sha256` should match `CJR_SOURCE.json`.
4. Review GitHub Actions test results and Railway build/deployment logs for that
   commit. Future pushes to `main` are deployed through the GitHub connection;
   routine releases must not use local source uploads.

The version endpoint is deployment information, not a cryptographic attestation.
A server administrator can change code/configuration or inspect plaintext in
memory. Reviewed deployment provenance does not prove administrator confidentiality.
See [the encryption boundary and migration details](web/STORAGE.md).

## Formally checked administrator-read conditions

The symbolic security model proves an exact necessary-and-sufficient condition
for recovering a target record's plaintext:

    CanRead ⇔ P ∨ ((K ∨ N) ∧ C)

P is already available plaintext, C a valid complete encrypted envelope, K its
correct encryption key, and N its correct session-link nonce. The proof is by
induction over attacker knowledge derivations, including key derivation and
interleaved encryption/decryption. It proves that database ciphertext plus a
captured nonce suffices without owner authorization, and that lookup hashes and
public version metadata do not supply missing secrets in the model.

These are explicitly conditional symbolic theorems, not proofs of AES security,
absence of side channels, or correctness of a Python-to-model translation. The
actual server decrypts records in memory and therefore does not provide
administrator confidentiality. See [the definitions, assumptions and proof guide](web/proofs/README.md)
and [the Lean proof](web/proofs/AdminRead.lean). The CI workflow checks these
proofs with checksum-pinned Lean 4.24.0 and audits their axiom dependencies. A
separate API regression demonstrates the database-plus-nonce recovery path.

## Voting and storage

Start a session and save its private owner link, enter options and the requested
number of selections, then publish the shared voting link. Both links have
browser-generated QR codes. Voters submit partial rankings or abstain; the owner
sees live ordered results, closes voting and can permanently clear session data.
Repeat protection is per browser, not verified identity. Tied eliminations remove
the greatest option ID. Multiple selections use sequential IRV, not proportional STV.

Poll contents, ballots and owner-session expiry values are encrypted at rest with
nonce-derived AES-GCM keys; only hashed lookup identifiers and operational metadata
remain visible. The server still receives keys in session links and decrypts in
memory to run Cangjie. Existing infrastructure backups are not rewritten. Never
commit databases, session links, credentials, `.env` files or volume exports.

## Local development

Use Python 3.12+ and Cangjie 1.0.5. The build helper supports Linux and macOS,
including a temporary macOS SDK compatibility adjustment, without requiring a
checkout of the CJR proof repository.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python scripts/build_runner.py
# Set the runtime library path for your Cangjie SDK:
# macOS: export DYLD_LIBRARY_PATH="$CANGJIE_HOME/runtime/lib/darwin_aarch64_cjnative"
# Linux: export LD_LIBRARY_PATH="$CANGJIE_HOME/runtime/lib/linux_x86_64_cjnative"
.venv/bin/python -m pytest tests_web -q
COOKIE_SECURE=0 .venv/bin/python -m uvicorn web.app:app --reload
npm ci
npm run test:qr
```

`CJC` can select the compiler. `DATABASE_PATH` defaults to `voting.sqlite`;
`COOKIE_SECURE=0` is only for local HTTP. Production uses HTTPS, one replica and
the existing SQLite volume mounted at `/data`. Do not recreate or remove that
volume to update the application. Encryption migrations run at startup.

## Deployment

Railway builds this repository's `Dockerfile` through its GitHub source connection.
The production service uses `DATABASE_PATH=/data/voting.sqlite`, secure cookies,
`/health`, and port `PORT` supplied by Railway. Deployment settings and the
existing persistent volume are described in `.railway/railway.ts`.

```sh
npm ci
railway config plan
railway config apply --yes
```

The GitHub workflow builds the Linux image, runs the API/encryption/migration
suite against its actual native runner, and independently decodes both QR codes.
To exercise a deployed instance and remove the temporary test poll afterwards:

```sh
python scripts/smoke_deployment.py https://your-host.example --clear
```

The bundled QR generator includes its MIT license in `web/static/qrcode.js`.
The runtime image preserves the Cangjie SDK license and third-party notices.
