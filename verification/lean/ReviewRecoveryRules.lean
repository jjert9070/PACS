import Std

/- Formal model for C review storage recovery and stage separation based on
   design sections 9.2, 12.3, 12.4, 16.1 and acceptance scenarios AT06, AT10, AT15.
   Models review_commit_transport.commit_review recovery after one failed commit
   and review_store.save_review stage/fileSaved/retryable invariants.
   HTTP transport, Firestore server atomicity and JSON decoding are outside this proof. -/
namespace PacsRules.ReviewRecovery

inductive ReceiptRead where
  | found (identityOk : Bool) (payloadOk : Bool)
  | failed (status : Option Nat)
  deriving DecidableEq

inductive HeadRead where
  | found (token : String)
  | failed (status : Option Nat)
  deriving DecidableEq

inductive ConflictKind where
  | staleVersion
  | operationPayloadMismatch
  deriving DecidableEq

inductive CommitOutcome where
  | saved
  | reused
  | conflict (kind : ConflictKind)
  | requestError (status : Option Nat)
  deriving DecidableEq

/-- HTTP statuses after which commit_review inspects stored evidence (9.2, 12.3, 12.4). -/
def recoverable (status : Option Nat) : Bool :=
  [none, some 400, some 403, some 409, some 412, some 500, some 502, some 503, some 504].contains status

theorem recovery_statuses_are_exact (status : Option Nat) :
    recoverable status = true ↔
      status = none ∨ status = some 400 ∨ status = some 403 ∨ status = some 409 ∨
      status = some 412 ∨ status = some 500 ∨ status = some 502 ∨ status = some 503 ∨
      status = some 504 := by
  simp [recoverable]

/-- Exact recovery transition of review_commit_transport.commit_review after a failed commit. -/
def recoverCommit (writeStatus : Option Nat) (expected : Option String)
    (receipt : ReceiptRead) (head : HeadRead) : CommitOutcome :=
  if recoverable writeStatus then
    match receipt with
    | .found identityOk payloadOk =>
      if !identityOk then .requestError none
      else if !payloadOk then .conflict .operationPayloadMismatch
      else .reused
    | .failed readStatus =>
      if readStatus = some 404 then
        match head with
        | .failed headStatus =>
          if headStatus = some 404 then .requestError writeStatus
          else .requestError headStatus
        | .found latestToken =>
          match expected with
          | none => .conflict .staleVersion
          | some prior =>
            if latestToken = prior then .requestError writeStatus
            else .conflict .staleVersion
      else .requestError readStatus
  else .requestError writeStatus

-- 1. Design 16.1 / AT15: Non-recoverable errors (e.g. 401 session expired) are never masked.
theorem unrelated_error_is_preserved (writeStatus : Option Nat) (expected : Option String)
    (receipt : ReceiptRead) (head : HeadRead) (unrelated : recoverable writeStatus = false) :
    recoverCommit writeStatus expected receipt head = .requestError writeStatus := by
  simp [recoverCommit, unrelated]

theorem session_expired_is_never_recoverable :
    recoverable (some 401) = false := by
  decide

-- 2. Design 12.4 / AT06: Idempotency and operation key reuse protection.
theorem matching_receipt_is_reused (writeStatus : Option Nat) (expected : Option String)
    (head : HeadRead) (inspect : recoverable writeStatus = true) :
    recoverCommit writeStatus expected (.found true true) head = .reused := by
  simp [recoverCommit, inspect]

theorem receipt_payload_mismatch_is_operation_conflict (writeStatus : Option Nat)
    (expected : Option String) (head : HeadRead) (inspect : recoverable writeStatus = true) :
    recoverCommit writeStatus expected (.found true false) head =
      .conflict .operationPayloadMismatch := by
  simp [recoverCommit, inspect]

theorem corrupted_receipt_never_succeeds_or_conflicts (writeStatus : Option Nat)
    (expected : Option String) (payloadOk : Bool) (head : HeadRead) :
    recoverCommit writeStatus expected (.found false payloadOk) head ≠ .reused ∧
    ∀ k, recoverCommit writeStatus expected (.found false payloadOk) head ≠ .conflict k := by
  constructor <;> simp [recoverCommit] <;> split <;> simp

-- 3. Design 12.3: Read errors never turn into success or conflict.
theorem non_404_receipt_read_error_is_preserved (writeStatus readStatus : Option Nat)
    (expected : Option String) (head : HeadRead)
    (inspect : recoverable writeStatus = true) (notMissing : readStatus ≠ some 404) :
    recoverCommit writeStatus expected (.failed readStatus) head = .requestError readStatus := by
  simp [recoverCommit, inspect, notMissing]

theorem non_404_receipt_read_error_never_succeeds_or_conflicts (writeStatus readStatus : Option Nat)
    (expected : Option String) (head : HeadRead) (notMissing : readStatus ≠ some 404) :
    recoverCommit writeStatus expected (.failed readStatus) head ≠ .reused ∧
    ∀ k, recoverCommit writeStatus expected (.failed readStatus) head ≠ .conflict k := by
  constructor <;> simp [recoverCommit, notMissing] <;> split <;> simp

theorem missing_receipt_and_missing_head_preserves_write_error (writeStatus : Option Nat)
    (expected : Option String) :
    recoverCommit writeStatus expected (.failed (some 404)) (.failed (some 404)) =
      .requestError writeStatus := by
  simp [recoverCommit]

theorem missing_receipt_and_head_read_error_never_succeeds_or_conflicts
    (writeStatus headStatus : Option Nat) (expected : Option String) :
    recoverCommit writeStatus expected (.failed (some 404)) (.failed headStatus) ≠ .reused ∧
    ∀ k, recoverCommit writeStatus expected (.failed (some 404)) (.failed headStatus) ≠ .conflict k := by
  constructor
  · simp [recoverCommit]; split <;> (try split) <;> simp
  · intro k; simp [recoverCommit]; split <;> (try split) <;> simp

-- 4. Design 12.4 / AT10: Version conflict requires actual head mismatch; unchanged head keeps error.
theorem missing_receipt_and_changed_head_is_stale_conflict (writeStatus : Option Nat)
    (prior current : String) (inspect : recoverable writeStatus = true) (stale : current ≠ prior) :
    recoverCommit writeStatus (some prior) (.failed (some 404)) (.found current) =
      .conflict .staleVersion := by
  simp [recoverCommit, inspect, stale]

theorem missing_receipt_create_with_existing_head_is_stale_conflict (writeStatus : Option Nat)
    (current : String) (inspect : recoverable writeStatus = true) :
    recoverCommit writeStatus none (.failed (some 404)) (.found current) =
      .conflict .staleVersion := by
  simp [recoverCommit, inspect]

theorem missing_receipt_and_unchanged_head_preserves_write_error (writeStatus : Option Nat)
    (token : String) :
    recoverCommit writeStatus (some token) (.failed (some 404)) (.found token) =
      .requestError writeStatus := by
  simp [recoverCommit]

-- 5. Converse global safety invariants (Design 9.2, 12.3, 12.4).
theorem failed_write_never_returns_saved (writeStatus : Option Nat) (expected : Option String)
    (receipt : ReceiptRead) (head : HeadRead) :
    recoverCommit writeStatus expected receipt head ≠ .saved := by
  cases hrec : recoverable writeStatus with
  | false => simp [recoverCommit, hrec]
  | true =>
    cases receipt with
    | found idOk payOk => cases idOk <;> cases payOk <;> simp [recoverCommit, hrec]
    | failed rStatus =>
      by_cases hr404 : rStatus = some 404
      · subst hr404
        cases head with
        | failed hStatus =>
          by_cases hh404 : hStatus = some 404 <;> simp [recoverCommit, hrec, hh404]
        | found tok =>
          cases expected with
          | none => simp [recoverCommit, hrec]
          | some prior =>
            by_cases heq : tok = prior <;> simp [recoverCommit, hrec, heq]
      · simp [recoverCommit, hrec, hr404]

theorem reused_requires_verified_matching_receipt (writeStatus : Option Nat)
    (expected : Option String) (receipt : ReceiptRead) (head : HeadRead)
    (h : recoverCommit writeStatus expected receipt head = .reused) :
    recoverable writeStatus = true ∧ receipt = .found true true := by
  cases hrec : recoverable writeStatus with
  | false => simp [recoverCommit, hrec] at h
  | true =>
    cases receipt with
    | found idOk payOk =>
      cases idOk <;> cases payOk <;> simp [recoverCommit, hrec] at h
      exact ⟨rfl, rfl⟩
    | failed rStatus =>
      by_cases hr404 : rStatus = some 404
      · subst hr404
        cases head with
        | failed hStatus =>
          by_cases hh404 : hStatus = some 404 <;> simp [recoverCommit, hrec, hh404] at h
        | found tok =>
          cases expected with
          | none => simp [recoverCommit, hrec] at h
          | some prior =>
            by_cases heq : tok = prior <;> simp [recoverCommit, hrec, heq] at h
      · simp [recoverCommit, hrec, hr404] at h

theorem conflict_requires_concrete_evidence (writeStatus : Option Nat)
    (expected : Option String) (receipt : ReceiptRead) (head : HeadRead) (kind : ConflictKind)
    (h : recoverCommit writeStatus expected receipt head = .conflict kind) :
    recoverable writeStatus = true ∧
    ((kind = .operationPayloadMismatch ∧ receipt = .found true false) ∨
     (kind = .staleVersion ∧ receipt = .failed (some 404) ∧
      ∃ tok, head = .found tok ∧ expected ≠ some tok)) := by
  cases hrec : recoverable writeStatus with
  | false => simp [recoverCommit, hrec] at h
  | true =>
    cases receipt with
    | found idOk payOk =>
      cases idOk <;> cases payOk <;> simp [recoverCommit, hrec] at h
      subst h
      exact ⟨rfl, Or.inl ⟨rfl, rfl⟩⟩
    | failed rStatus =>
      by_cases hr404 : rStatus = some 404
      · subst hr404
        cases head with
        | failed hStatus =>
          by_cases hh404 : hStatus = some 404 <;> simp [recoverCommit, hrec, hh404] at h
        | found tok =>
          cases expected with
          | none =>
            simp [recoverCommit, hrec] at h
            subst h
            exact ⟨rfl, Or.inr ⟨rfl, rfl, tok, rfl, by simp⟩⟩
          | some prior =>
            by_cases heq : tok = prior
            · simp [recoverCommit, hrec, heq] at h
            · simp [recoverCommit, hrec, heq] at h
              subst h
              exact ⟨rfl, Or.inr ⟨rfl, rfl, tok, rfl, fun hEq => heq (Option.some.inj hEq).symm⟩⟩
      · simp [recoverCommit, hrec, hr404] at h

-- 6. Design 9.2 & 12.3: Stage separation between validation, result file, and metadata commit.
inductive SaveStage where
  | validation
  | resultFile
  | metadata
  | complete
  deriving DecidableEq

inductive SaveStatus where
  | saved
  | reused
  | conflict
  | rejected
  | failed
  deriving DecidableEq

structure SaveSummary where
  status : SaveStatus
  stage : SaveStage
  fileSaved : Bool
  retryable : Bool
  pendingKept : Bool
  deriving DecidableEq

inductive SaveEvent where
  | validationRejected
  | validationFailed
  | resultFileFailed
  | metadataFailed (hasProcessing : Bool)
  | metadataConflict (hasProcessing : Bool)
  | committed (hasProcessing : Bool) (isReused : Bool)
  deriving DecidableEq

def classifySave (event : SaveEvent) : SaveSummary :=
  match event with
  | .validationRejected => ⟨.rejected, .validation, false, false, false⟩
  | .validationFailed => ⟨.failed, .validation, false, false, false⟩
  | .resultFileFailed => ⟨.failed, .resultFile, false, false, false⟩
  | .metadataFailed hasProc => ⟨.failed, .metadata, hasProc, true, true⟩
  | .metadataConflict hasProc => ⟨.conflict, .metadata, hasProc, false, false⟩
  | .committed hasProc isReused =>
    ⟨if isReused then .reused else .saved, .complete, hasProc, false, false⟩

theorem result_file_failure_never_reports_file_saved_or_complete :
    (classifySave .resultFileFailed).fileSaved = false ∧
    (classifySave .resultFileFailed).stage = .resultFile ∧
    (classifySave .resultFileFailed).retryable = false ∧
    (classifySave .resultFileFailed).pendingKept = false := by
  simp [classifySave]

theorem pending_kept_iff_retryable (event : SaveEvent) :
    (classifySave event).pendingKept = (classifySave event).retryable := by
  cases event <;> simp [classifySave]

theorem metadata_failure_is_retryable_and_tracks_file_saved (hasProc : Bool) :
    (classifySave (.metadataFailed hasProc)).status = .failed ∧
    (classifySave (.metadataFailed hasProc)).stage = .metadata ∧
    (classifySave (.metadataFailed hasProc)).fileSaved = hasProc ∧
    (classifySave (.metadataFailed hasProc)).retryable = true := by
  simp [classifySave]

theorem complete_stage_requires_saved_or_reused (event : SaveEvent)
    (h : (classifySave event).stage = .complete) :
    (classifySave event).status = .saved ∨ (classifySave event).status = .reused := by
  cases event with
  | validationRejected => simp [classifySave] at h
  | validationFailed => simp [classifySave] at h
  | resultFileFailed => simp [classifySave] at h
  | metadataFailed _ => simp [classifySave] at h
  | metadataConflict _ => simp [classifySave] at h
  | committed _ isReused => cases isReused <;> simp [classifySave]

#print axioms recovery_statuses_are_exact
#print axioms unrelated_error_is_preserved
#print axioms session_expired_is_never_recoverable
#print axioms matching_receipt_is_reused
#print axioms receipt_payload_mismatch_is_operation_conflict
#print axioms corrupted_receipt_never_succeeds_or_conflicts
#print axioms non_404_receipt_read_error_is_preserved
#print axioms non_404_receipt_read_error_never_succeeds_or_conflicts
#print axioms missing_receipt_and_missing_head_preserves_write_error
#print axioms missing_receipt_and_head_read_error_never_succeeds_or_conflicts
#print axioms missing_receipt_and_changed_head_is_stale_conflict
#print axioms missing_receipt_create_with_existing_head_is_stale_conflict
#print axioms missing_receipt_and_unchanged_head_preserves_write_error
#print axioms failed_write_never_returns_saved
#print axioms reused_requires_verified_matching_receipt
#print axioms conflict_requires_concrete_evidence
#print axioms result_file_failure_never_reports_file_saved_or_complete
#print axioms pending_kept_iff_retryable
#print axioms metadata_failure_is_retryable_and_tracks_file_saved
#print axioms complete_stage_requires_saved_or_reused

end PacsRules.ReviewRecovery
