import Std

/-!
A symbolic knowledge model for the deployed server-side encryption protocol.
This is NOT a computational security proof of AES-GCM/HKDF or a verified Python
refinement. Nonces and keys are unguessable atoms. Ciphertext atoms denote valid
complete envelopes, including IV, tag and authenticated context. Plaintext atoms
do not contain further cryptographic secrets. Initial knowledge includes all
plaintext, keys and nonces obtained through auxiliary channels or public parsing.

The administrator can apply the public KDF, encrypt known plaintext, decrypt
with the matching key, and hash a known nonce. There is deliberately no rule
for inverting a lookup hash, guessing a secret, or breaking encryption.
-/
namespace Cjr.Voting.AdminRead

abbrev Poll := Nat
abbrev Record := Nat

inductive Fact where
  | nonce : Poll → Fact
  | key : Poll → Fact
  | ciphertext : Poll → Record → Fact
  | plaintext : Poll → Record → Fact
  | lookupHash : Poll → Fact
  | publicMetadata : Nat → Fact
  deriving DecidableEq, Repr

abbrev View := Fact → Prop

/-- Finite derivations of attacker knowledge, rather than defining readability
as the condition that we intend to prove. Encrypt/decrypt can be interleaved. -/
inductive Knows (v : View) : Fact → Prop where
  | observed {f} : v f → Knows v f
  | deriveKey {p} : Knows v (.nonce p) → Knows v (.key p)
  | decrypt {p r} : Knows v (.key p) → Knows v (.ciphertext p r) →
      Knows v (.plaintext p r)
  | encrypt {p r} : Knows v (.key p) → Knows v (.plaintext p r) →
      Knows v (.ciphertext p r)
  | hashNonce {p} : Knows v (.nonce p) → Knows v (.lookupHash p)

/-- A closed-form invariant on every derivation. In particular, encrypting and
then decrypting cannot bootstrap knowledge without an observed secret or message. -/
def Evidence (v : View) : Fact → Prop
  | .nonce p => v (.nonce p)
  | .key p => v (.key p) ∨ v (.nonce p)
  | .ciphertext p r => v (.ciphertext p r) ∨
      ((v (.key p) ∨ v (.nonce p)) ∧ v (.plaintext p r))
  | .plaintext p r => v (.plaintext p r) ∨
      ((v (.key p) ∨ v (.nonce p)) ∧ v (.ciphertext p r))
  | .lookupHash p => v (.lookupHash p) ∨ v (.nonce p)
  | .publicMetadata i => v (.publicMetadata i)

theorem evidence_observed {v : View} {f : Fact} (h : v f) : Evidence v f := by
  cases f with
  | nonce => exact h
  | key => exact Or.inl h
  | ciphertext => exact Or.inl h
  | plaintext => exact Or.inl h
  | lookupHash => exact Or.inl h
  | publicMetadata => exact h

theorem derivation_sound {v : View} {f : Fact} (h : Knows v f) : Evidence v f := by
  induction h with
  | observed h => exact evidence_observed h
  | deriveKey _ ih => exact Or.inr ih
  | decrypt _ _ keyEvidence cipherEvidence =>
      rcases cipherEvidence with cipher | ⟨_, plain⟩
      · exact Or.inr ⟨keyEvidence, cipher⟩
      · exact Or.inl plain
  | encrypt _ _ keyEvidence plainEvidence =>
      rcases plainEvidence with plain | ⟨_, cipher⟩
      · exact Or.inr ⟨keyEvidence, plain⟩
      · exact Or.inl cipher
  | hashNonce _ ih => exact Or.inr ih

/-- A necessary AND sufficient condition for recovery of a target plaintext. -/
theorem can_read_iff (v : View) (p : Poll) (r : Record) :
    Knows v (.plaintext p r) ↔
      v (.plaintext p r) ∨
        ((v (.key p) ∨ v (.nonce p)) ∧ v (.ciphertext p r)) := by
  constructor
  · exact derivation_sound
  · intro h
    rcases h with plain | ⟨keyOrNonce, cipher⟩
    · exact .observed plain
    · apply Knows.decrypt _ (.observed cipher)
      rcases keyOrNonce with key | nonce
      · exact .observed key
      · exact .deriveKey (.observed nonce)

/-- Necessary-condition direction alone; no assumption about ciphertext access. -/
theorem necessary_conditions {v : View} {p : Poll} {r : Record}
    (h : Knows v (.plaintext p r)) :
    v (.plaintext p r) ∨
      ((v (.key p) ∨ v (.nonce p)) ∧ v (.ciphertext p r)) :=
  (can_read_iff v p r).mp h

/-- Secrecy under explicitly stated observations, for arbitrary derivation length. -/
theorem cannot_read_without_plaintext_or_secrets (v : View) (p : Poll) (r : Record)
    (noPlain : ¬ v (.plaintext p r)) (noKey : ¬ v (.key p))
    (noNonce : ¬ v (.nonce p)) : ¬ Knows v (.plaintext p r) := by
  intro readable
  rcases necessary_conditions readable with plain | ⟨keyOrNonce, _⟩
  · exact noPlain plain
  · rcases keyOrNonce with key | nonce
    · exact noKey key
    · exact noNonce nonce

/-- No owner credential is a premise: the KDF/decryption path bypasses API roles. -/
theorem nonce_and_ciphertext_suffice (v : View) (p : Poll) (r : Record)
    (nonce : v (.nonce p)) (cipher : v (.ciphertext p r)) :
    Knows v (.plaintext p r) :=
  .decrypt (.deriveKey (.observed nonce)) (.observed cipher)

theorem plaintext_observation_suffices (v : View) (p : Poll) (r : Record)
    (plain : v (.plaintext p r)) : Knows v (.plaintext p r) :=
  .observed plain

/-- An idealized database-only view: a valid ciphertext and a lookup hash.
The hash does not make its preimage an observed nonce. -/
def databaseView (p : Poll) (r : Record) : View := fun f =>
  f = .ciphertext p r ∨ f = .lookupHash p

theorem database_only_cannot_read (p : Poll) (r : Record) :
    ¬ Knows (databaseView p r) (.plaintext p r) := by
  rw [can_read_iff]
  simp [databaseView]

/-- Adding opaque public version/build metadata changes no recovery ability.
Secret-bearing metadata must instead be classified as observed secrets/data. -/
def withPublicMetadata (v : View) : View := fun f =>
  v f ∨ ∃ i, f = .publicMetadata i

theorem version_metadata_does_not_change_readability (v : View) (p : Poll) (r : Record) :
    Knows (withPublicMetadata v) (.plaintext p r) ↔ Knows v (.plaintext p r) := by
  simp only [can_read_iff]
  simp [withPublicMetadata]

/-- Access statements describe availability, not merely a role name. Plaintext
availability includes request bodies, memory, old backups, logs and prior knowledge. -/
structure Access where
  plaintextAvailable : Prop
  databaseReadable : Prop
  keyAvailable : Prop
  nonceAvailable : Prop

/-- A view exposing exactly the declared sources for one target record. -/
def accessView (a : Access) (p : Poll) (r : Record) : View := fun f =>
  match f with
  | .plaintext q s => q = p ∧ s = r ∧ a.plaintextAvailable
  | .ciphertext q s => q = p ∧ s = r ∧ a.databaseReadable
  | .key q => q = p ∧ a.keyAvailable
  | .nonce q => q = p ∧ a.nonceAvailable
  | .lookupHash q => q = p ∧ a.databaseReadable
  | .publicMetadata _ => True

/-- Operational access condition, written as P ∨ ((K ∨ N) ∧ C). -/
theorem administrator_access_iff (a : Access) (p : Poll) (r : Record) :
    Knows (accessView a p r) (.plaintext p r) ↔
      a.plaintextAvailable ∨
        ((a.keyAvailable ∨ a.nonceAvailable) ∧ a.databaseReadable) := by
  simpa [accessView] using can_read_iff (accessView a p r) p r

/-- The current deployment admits an administrator recovery path whenever the
administrator can read the database and observe a request's session nonce. -/
theorem current_server_admin_can_read (a : Access) (p : Poll) (r : Record)
    (database : a.databaseReadable) (request : a.nonceAvailable) :
    Knows (accessView a p r) (.plaintext p r) := by
  apply (administrator_access_iff a p r).mpr
  exact Or.inr ⟨Or.inr request, database⟩

end Cjr.Voting.AdminRead
