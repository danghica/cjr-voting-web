# Necessary conditions for administrator recovery of poll plaintext

The target is recovery of a particular record's complete plaintext. This is not
an assertion that metadata, lengths, vote counts inferred from row counts, or
other partial information are hidden.

For a target poll and record, define:

- **P**: its plaintext is already available to the observer, for example through
  a request body, process memory, logs, a historical backup, collusion, or prior
  knowledge.
- **C**: the observer has the record's valid encrypted envelope, including its
  IV, authentication tag and associated-data context.
- **K**: the observer has the correct record encryption key.
- **N**: the observer has the correct session-link nonce, from which the public
  HKDF algorithm derives that key. The AES-GCM IV is a different value; possessing
  the IV is not the same as possessing N.

In the symbolic model defined in `AdminRead.lean`, the exact theorem is:

    CanRead ⇔ P ∨ ((K ∨ N) ∧ C)

Both directions are proved. Consequently, if the observer can derive a plaintext
without already having it, the observer must have a valid encrypted envelope and
its key or session nonce. If P, K and N are absent, no finite sequence of the
model's operations reveals the plaintext, even when ciphertext and lookup hashes
are available.

## Formal model and proof

`Knows` is an inductively defined attacker knowledge relation. Its rules are:
observing a fact; deriving a key from a nonce; encrypting known plaintext with a
known key; decrypting a valid envelope with its matching key; and computing a
lookup hash from a nonce. Encryptions and decryptions may be interleaved for
arbitrary polls, records and derivation lengths.

`derivation_sound` proves by induction an invariant on every such derivation.
For plaintext, the invariant is exactly P or a directly observed encrypted
record with K or N. The encryption case prevents circular reasoning: constructing
a ciphertext first requires known plaintext, so encrypt/decrypt cycles cannot
bootstrap a secret. `can_read_iff` proves the converse by constructing either
an observation or a key-derivation/decryption derivation.

`administrator_access_iff` states the same result for an explicit access profile.
`current_server_admin_can_read` proves the database-plus-request-nonce recovery
path. `database_only_cannot_read` proves the database-only corollary under this
model. `version_metadata_does_not_change_readability` proves that adding arbitrary
public build/version metadata neither grants nor removes plaintext recovery.

## Correspondence with the running implementation

The correspondence is a source review plus an executable regression, not a
machine-checked translation of Python or the deployed binary:

- `web/storage.py:_cipher` derives the key from the session nonce alone.
- `web/storage.py:unseal` decrypts the valid envelope given that nonce and its
  public record context; it takes no owner password or cookie.
- `web/app.py` receives the nonce in session URL paths. `poll` decrypts poll data;
  `submit` decrypts ballots before invoking the Cangjie runner. A server
  administrator who can read the database and observe a session request therefore
  satisfies C and N. Reading a decrypted request or process buffer satisfies P.
- Application owner authorization protects the public results API. It is not a
  cryptographic prerequisite for a server operator's direct decryption.
- The regression in `tests_web/test_encryption.py` demonstrates recovery from an
  encrypted database row and voting-link nonce while the public results endpoint
  still denies the voter. It uses only generated temporary test data.

The theorem does not claim that an administrator automatically knows every
inactive poll's nonce. The exposure condition must actually hold for the target.
Previously created plaintext backups are one possible P exposure; their existence
is not assumed for every deployment.

## Assumptions and precise limits

These are conditional symbolic theorems, not an unconditional theorem about every
possible real-world attack or about AES-GCM/HKDF security:

- Keys and session nonces are unguessable symbolic atoms. There are no brute-force,
  hash-inversion, cryptanalytic, side-channel or memory-corruption attack rules.
- Ciphertext atoms denote authentic complete records with their matching context;
  arbitrary damaged bytes are not valid C. Actual `unseal` fails authentication
  on tampering.
- Public metadata atoms carry no secrets or target plaintext. If a real version
  report exposes such values, they must instead be classified as P, K or N; the
  metadata-only theorem does not apply to that leak.
- Payloads are opaque content atoms, not containers of further cryptographic
  secrets. Extra secrets learned from auxiliary channels or public parsing must
  be represented in the observer's initial knowledge. No secrecy claim is made
  for independently known or inferred plaintext.
- Observations are cumulative: capturing N once can enable later decryption of
  retained ciphertext. A role name alone is not an access observation.
- A cryptanalytic break or a successful guess can invalidate the model's necessary
  condition about *initially observed* K/N. This proof gives no numerical bound
  on those events and does not cover browser, OS, hosting-platform, compiler or
  Python implementation compromise.

In particular, the main `can_read_iff`, necessary-condition, invariant, and
nonce-plus-ciphertext proofs depend on no Lean axioms. The convenience corollaries
use at most Lean's standard `propext` and `Quot.sound`. There are no admitted
proofs, project-defined logical axioms, `native_decide` computations, finite-profile
enumerations, or assumptions asserting the conclusion. Cryptographic idealization
is explicitly built into the model's allowed rules, not proved by the kernel.

## Reproduce the check

Use Lean 4.24.0 with its bundled `Std`; no Mathlib or CJR library build is needed:

```sh
LEAN=/absolute/path/to/lean sh web/proofs/check.sh
```

The script checks the theorem file, writes compiled proof artifacts to a temporary
directory, and prints theorem axiom dependencies using `AuditAdminRead.lean`.
The website's CI checks the same proofs. No production encryption or access-control
behavior is changed by this proof development.
