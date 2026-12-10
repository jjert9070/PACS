import Std

/- Commercial Web PACS Phase 1 (FastAPI) + Phase 2 (Orthanc DICOMweb) + B 3rd-round
   (dicom_window & line_profile) formal invariants for intergrationBCv3.
   Pure integer/boolean logic models; not proofs of runtime network I/O or live WebGL. -/
namespace PacsRules

namespace CommercialApiDicomWeb

/-! ## 1. FastAPI Bearer Auth, UID Derivation, Conflict & Upload Limit -/

def authHttpStatus (hasBearerPrefix tokenNonEmpty lookupOk : Bool) : Nat :=
  if !hasBearerPrefix || !tokenNonEmpty || !lookupOk then 401 else 200

theorem missing_or_empty_bearer_returns_401 (lookupOk : Bool) :
    authHttpStatus false true lookupOk = 401 ∧ authHttpStatus true false lookupOk = 401 := by
  unfold authHttpStatus
  simp

theorem unverified_token_never_grants_session (hasBearer tokenNonEmpty : Bool) :
    authHttpStatus hasBearer tokenNonEmpty false = 401 := by
  unfold authHttpStatus
  cases hasBearer <;> cases tokenNonEmpty <;> rfl

def effectiveSessionUid (verifiedUid _clientHeaderUid : Nat) : Nat :=
  verifiedUid

theorem client_uid_header_ignored_uses_verified_uid (verifiedUid header1 header2 : Nat) :
    effectiveSessionUid verifiedUid header1 = verifiedUid ∧
      effectiveSessionUid verifiedUid header1 = effectiveSessionUid verifiedUid header2 :=
  ⟨rfl, rfl⟩

inductive SaveStatus where
  | saved
  | reused
  | conflict
  | rejected
  | failed
  deriving DecidableEq, Repr

def saveStatusToHttp (s : SaveStatus) : Nat :=
  match s with
  | .saved => 200
  | .reused => 200
  | .conflict => 409
  | .rejected => 422
  | .failed => 502

theorem review_or_report_conflict_maps_to_409 :
    saveStatusToHttp .conflict = 409 := rfl

def uploadSizeHttpStatus (byteCount maxBytes : Nat) : Nat :=
  if byteCount > maxBytes then 413 else 200

theorem oversized_upload_rejected_with_413 (byteCount maxBytes : Nat) (h : byteCount > maxBytes) :
    uploadSizeHttpStatus byteCount maxBytes = 413 := by
  unfold uploadSizeHttpStatus
  simp [h]

/-! ## 2. Orthanc DICOMweb Staged Probe, WADO-RS & STOW-RS Integrity -/

def dicomWebReady (tcpOk serviceOk : Bool) : Bool :=
  tcpOk && serviceOk

theorem dicomweb_ready_requires_both_tcp_and_service_ok (tcpOk serviceOk : Bool)
    (h : dicomWebReady tcpOk serviceOk = true) :
    tcpOk = true ∧ serviceOk = true := by
  unfold dicomWebReady at h
  simp only [Bool.and_eq_true] at h
  exact h

theorem tcp_failure_skips_service_probe_and_not_ready (serviceOk : Bool) :
    dicomWebReady false serviceOk = false := rfl

def acceptWadoPayload (hasPart10Magic : Bool) (byteCount maxBytes : Nat) : Bool :=
  hasPart10Magic && decide (132 ≤ byteCount) && decide (byteCount ≤ maxBytes)

theorem wado_requires_part10_magic_and_size_limit (hasMagic : Bool) (byteCount maxBytes : Nat)
    (h : acceptWadoPayload hasMagic byteCount maxBytes = true) :
    hasMagic = true ∧ 132 ≤ byteCount ∧ byteCount ≤ maxBytes := by
  unfold acceptWadoPayload at h
  simp only [Bool.and_eq_true, decide_eq_true_eq] at h
  exact ⟨h.1.1, h.1.2, h.2⟩

def acceptStowUpload (bDecoderOk hasPart10Magic : Bool) (byteCount maxBytes : Nat) : Bool :=
  bDecoderOk && acceptWadoPayload hasPart10Magic byteCount maxBytes

theorem stow_requires_b_validation_and_part10_magic (bOk hasMagic : Bool) (byteCount maxBytes : Nat)
    (h : acceptStowUpload bOk hasMagic byteCount maxBytes = true) :
    bOk = true ∧ hasMagic = true ∧ 132 ≤ byteCount ∧ byteCount ≤ maxBytes := by
  unfold acceptStowUpload at h
  simp only [Bool.and_eq_true] at h
  have hw := wado_requires_part10_magic_and_size_limit hasMagic byteCount maxBytes h.2
  exact ⟨h.1, hw.1, hw.2.1, hw.2.2⟩

/-! ## 3. B 3rd-Round dicom_window & line_profile Boundaries -/

def acceptWindowPreset (isGrayscale isCt presetKnown : Bool) (width : Int) : Bool :=
  isGrayscale && isCt && presetKnown && decide (1 ≤ width)

theorem window_preset_requires_ct_and_positive_width
    (isGray isCt known : Bool) (width : Int)
    (h : acceptWindowPreset isGray isCt known width = true) :
    isGray = true ∧ isCt = true ∧ known = true ∧ 1 ≤ width := by
  unfold acceptWindowPreset at h
  simp only [Bool.and_eq_true, decide_eq_true_eq] at h
  exact ⟨h.1.1.1, h.1.1.2, h.1.2, h.2⟩

def lineSampleCount (x1 y1 x2 y2 : Int) : Nat :=
  max (Int.natAbs (x2 - x1)) (Int.natAbs (y2 - y1)) + 1

theorem line_profile_sample_count_at_least_one (x1 y1 x2 y2 : Int) :
    1 ≤ lineSampleCount x1 y1 x2 y2 := by
  unfold lineSampleCount
  omega

theorem line_profile_sample_count_symmetric (x1 y1 x2 y2 : Int) :
    lineSampleCount x1 y1 x2 y2 = lineSampleCount x2 y2 x1 y1 := by
  unfold lineSampleCount
  have hx : Int.natAbs (x2 - x1) = Int.natAbs (x1 - x2) := by
    have hneg : x2 - x1 = -(x1 - x2) := by omega
    rw [hneg, Int.natAbs_neg]
  have hy : Int.natAbs (y2 - y1) = Int.natAbs (y1 - y2) := by
    have hneg : y2 - y1 = -(y1 - y2) := by omega
    rw [hneg, Int.natAbs_neg]
  rw [hx, hy]

/-! ## 4. Server-Trusted Role Authorization & Pending vs Resolved Holds -/

inductive UserRole where
  | viewer
  | reviewer
  | admin
  deriving DecidableEq, Repr

def serverEffectiveCallerRole (storedRole : UserRole) (_clientClaimedRole : Option UserRole) : UserRole :=
  storedRole

def canChangeUserRole (storedCallerRole : UserRole) (_clientClaimedRole : Option UserRole)
    (callerUid targetUid : Nat) : Bool :=
  (serverEffectiveCallerRole storedCallerRole _clientClaimedRole == .admin) &&
    decide (callerUid ≠ targetUid)

theorem client_claimed_admin_never_elevates_non_admin
    (storedRole : UserRole) (claimed : Option UserRole) (callerUid targetUid : Nat)
    (hNotAdmin : storedRole ≠ .admin) :
    canChangeUserRole storedRole claimed callerUid targetUid = false := by
  unfold canChangeUserRole serverEffectiveCallerRole
  cases storedRole with
  | viewer => rfl
  | reviewer => rfl
  | admin => contradiction

theorem self_role_change_always_rejected
    (storedRole : UserRole) (claimed : Option UserRole) (uid : Nat) :
    canChangeUserRole storedRole claimed uid uid = false := by
  unfold canChangeUserRole
  simp

def isUnresolvedPendingHold (inPendingTable inResolvedTable : Bool) : Bool :=
  inPendingTable && !inResolvedTable

theorem resolved_hold_excluded_from_pending_queue (inPending : Bool) :
    isUnresolvedPendingHold inPending true = false := by
  unfold isUnresolvedPendingHold
  simp

def resolveUserRole (dbRole : Option UserRole) (isBootstrapAdmin : Bool) : UserRole :=
  match dbRole with
  | some r => r
  | none => if isBootstrapAdmin then .admin else .viewer

theorem db_role_overrides_bootstrap_admin (r : UserRole) (isBoot : Bool) :
    resolveUserRole (some r) isBoot = r := rfl

def validFrameContextAndRoi (frameIndex frameCount : Nat) (hasRoi hasRoiStats : Bool) : Bool :=
  decide (frameIndex < frameCount) && (hasRoi == hasRoiStats)

theorem valid_frame_context_requires_in_bounds_and_matching_roi_stats
    (frameIndex frameCount : Nat) (hasRoi hasRoiStats : Bool)
    (h : validFrameContextAndRoi frameIndex frameCount hasRoi hasRoiStats = true) :
    frameIndex < frameCount ∧ hasRoi = hasRoiStats := by
  unfold validFrameContextAndRoi at h
  simp only [Bool.and_eq_true, decide_eq_true_eq, beq_iff_eq] at h
  exact h

inductive HoldStatus where
  | on_hold
  | held
  | conflict
  | confirmed
  deriving DecidableEq, Repr

def normalizeHoldBeforeStatus (s : HoldStatus) : HoldStatus :=
  match s with
  | .held => .on_hold
  | other => other

def resolveHoldAfterStatus (before : HoldStatus) (actionOk : Bool) : HoldStatus :=
  let norm := normalizeHoldBeforeStatus before
  if actionOk && (norm == .on_hold || norm == .conflict) then .confirmed else norm

theorem held_and_on_hold_normalize_and_resolve_to_confirmed :
    normalizeHoldBeforeStatus .held = .on_hold ∧
      resolveHoldAfterStatus .held true = .confirmed ∧
      resolveHoldAfterStatus .on_hold true = .confirmed ∧
      resolveHoldAfterStatus .conflict true = .confirmed :=
  ⟨rfl, rfl, rfl, rfl⟩

end CommercialApiDicomWeb

#print axioms CommercialApiDicomWeb.missing_or_empty_bearer_returns_401
#print axioms CommercialApiDicomWeb.unverified_token_never_grants_session
#print axioms CommercialApiDicomWeb.client_uid_header_ignored_uses_verified_uid
#print axioms CommercialApiDicomWeb.review_or_report_conflict_maps_to_409
#print axioms CommercialApiDicomWeb.oversized_upload_rejected_with_413
#print axioms CommercialApiDicomWeb.dicomweb_ready_requires_both_tcp_and_service_ok
#print axioms CommercialApiDicomWeb.tcp_failure_skips_service_probe_and_not_ready
#print axioms CommercialApiDicomWeb.wado_requires_part10_magic_and_size_limit
#print axioms CommercialApiDicomWeb.stow_requires_b_validation_and_part10_magic
#print axioms CommercialApiDicomWeb.window_preset_requires_ct_and_positive_width
#print axioms CommercialApiDicomWeb.line_profile_sample_count_at_least_one
#print axioms CommercialApiDicomWeb.line_profile_sample_count_symmetric
#print axioms CommercialApiDicomWeb.client_claimed_admin_never_elevates_non_admin
#print axioms CommercialApiDicomWeb.self_role_change_always_rejected
#print axioms CommercialApiDicomWeb.resolved_hold_excluded_from_pending_queue
#print axioms CommercialApiDicomWeb.db_role_overrides_bootstrap_admin
#print axioms CommercialApiDicomWeb.valid_frame_context_requires_in_bounds_and_matching_roi_stats
#print axioms CommercialApiDicomWeb.held_and_on_hold_normalize_and_resolve_to_confirmed

end PacsRules
