import Std

/- C 3rd-round (Issue #50) formal invariants:
   - Report snapshot immutability and study/owner scoping (C-D01, C-D02, C-D03)
   - Multi-frame DICOM index gating (C-D04)
   - Audit log immutability, secret blocking, and role-escalation prevention (C-D05)
   - Hold resolution reason/state gating and anonymized export verification (C-D08, C-D09)
   Pure finite/integer logic models; not proofs of runtime I/O or live Firebase deployment. -/
namespace PacsRules

namespace Cv3ReportAudit

/-! ## C-D01 / C-D02: Report authorization and snapshot immutability -/

structure ReportSaveRequest where
  authValid : Bool
  ownerMatches : Bool
  authorMatches : Bool
  studyMatchesRef : Bool
  expectedVersionMatches : Bool
  deriving DecidableEq, Repr

inductive ReportSaveDecision where
  | saved
  | conflict
  | rejected
  | failed
  deriving DecidableEq, Repr

def decideReportSave (r : ReportSaveRequest) : ReportSaveDecision :=
  if !r.authValid then .failed
  else if !r.ownerMatches || !r.authorMatches || !r.studyMatchesRef then .rejected
  else if !r.expectedVersionMatches then .conflict
  else .saved

theorem report_cross_study_rejected (r : ReportSaveRequest)
    (ha : r.authValid = true) (hstudy : r.studyMatchesRef = false) :
    decideReportSave r = .rejected := by
  unfold decideReportSave
  simp [ha, hstudy]

theorem report_cross_owner_or_author_rejected (r : ReportSaveRequest)
    (ha : r.authValid = true) (hbad : r.ownerMatches = false ∨ r.authorMatches = false) :
    decideReportSave r = .rejected := by
  unfold decideReportSave
  rcases hbad with h1 | h2
  · simp [ha, h1]
  · simp [ha, h2]

/- Frozen report version map: updating a review record never mutates saved report versions. -/
structure StoreState where
  reviewRev : Nat
  reportVersionNote : Nat → Option Nat

def advanceReview (s : StoreState) : StoreState :=
  { s with reviewRev := s.reviewRev + 1 }

theorem saved_report_version_immutable_on_review_advance (s : StoreState) (v : Nat) :
    (advanceReview s).reportVersionNote v = s.reportVersionNote v := rfl

/-! ## C-D04: Multi-frame index bounds -/

def acceptFrameIndex (isDicom : Bool) (multiframeEnabled : Bool) (frameIndex frameCount : Int) : Bool :=
  (0 ≤ frameIndex) &&
  (if isDicom && multiframeEnabled then frameIndex < frameCount else frameIndex == 0 && 1 ≤ frameCount)

theorem accepted_frame_in_range (isDicom multiframeEnabled : Bool) (frameIndex frameCount : Int)
    (h : acceptFrameIndex isDicom multiframeEnabled frameIndex frameCount = true) :
    0 ≤ frameIndex ∧ frameIndex < frameCount := by
  unfold acceptFrameIndex at h
  cases isDicom <;> cases multiframeEnabled <;>
    simp only [Bool.and_eq_true, Bool.true_and, Bool.false_and, Bool.false_eq_true, ↓reduceIte,
      decide_eq_true_eq, beq_iff_eq] at h <;> omega

theorem raster_nonzero_frame_rejected (multiframeEnabled : Bool) (frameIndex frameCount : Int)
    (hnz : frameIndex ≠ 0) :
    acceptFrameIndex false multiframeEnabled frameIndex frameCount = false := by
  unfold acceptFrameIndex
  simp only [Bool.false_and, Bool.false_eq_true, ↓reduceIte, Bool.and_eq_false_iff,
    decide_eq_false_iff_not, beq_eq_false_iff_ne]
  right; left; exact hnz

theorem out_of_range_frame_rejected (isDicom multiframeEnabled : Bool) (frameIndex frameCount : Int)
    (hoob : frameIndex < 0 ∨ frameCount ≤ frameIndex) :
    acceptFrameIndex isDicom multiframeEnabled frameIndex frameCount = false := by
  by_cases h : acceptFrameIndex isDicom multiframeEnabled frameIndex frameCount = true
  · have hr := accepted_frame_in_range isDicom multiframeEnabled frameIndex frameCount h
    omega
  · cases hc : acceptFrameIndex isDicom multiframeEnabled frameIndex frameCount <;> simp_all

/-! ## C-D05: Audit log immutability and role-escalation prevention -/

inductive Role where
  | viewer
  | reviewer
  | admin
  deriving DecidableEq, Repr

def allowRoleChange (callerRole : Role) (sameUser : Bool) (reasonNonEmpty : Bool) : Bool :=
  (callerRole == .admin) && !sameUser && reasonNonEmpty

theorem non_admin_role_change_denied (callerRole : Role) (sameUser reasonNonEmpty : Bool)
    (h : callerRole ≠ .admin) :
    allowRoleChange callerRole sameUser reasonNonEmpty = false := by
  unfold allowRoleChange
  cases callerRole <;> simp_all

theorem self_role_escalation_denied (callerRole : Role) (reasonNonEmpty : Bool) :
    allowRoleChange callerRole true reasonNonEmpty = false := by
  unfold allowRoleChange
  simp

def allowAuditDelete (_callerRole : Role) : Bool := false

theorem audit_delete_always_denied (callerRole : Role) :
    allowAuditDelete callerRole = false := rfl

def acceptAuditPayload (containsSecret containsRawBytes : Bool) : Bool :=
  !containsSecret && !containsRawBytes

theorem secret_or_raw_bytes_rejected_from_audit (containsSecret containsRawBytes : Bool)
    (h : containsSecret = true ∨ containsRawBytes = true) :
    acceptAuditPayload containsSecret containsRawBytes = false := by
  unfold acceptAuditPayload
  rcases h with h1 | h2
  · simp [h1]
  · simp [h2]

/-! ## C-D08 & C-D09: Hold resolution and anonymized export gating -/

def acceptHoldResolution (isHeldOrConflict reasonNonEmpty isReassign changedLink : Bool) : Bool :=
  isHeldOrConflict && reasonNonEmpty && (!isReassign || changedLink)

theorem hold_resolution_requires_held_state_and_reason
    (isHeldOrConflict reasonNonEmpty isReassign changedLink : Bool)
    (h : acceptHoldResolution isHeldOrConflict reasonNonEmpty isReassign changedLink = true) :
    isHeldOrConflict = true ∧ reasonNonEmpty = true := by
  unfold acceptHoldResolution at h
  simp only [Bool.and_eq_true] at h
  exact h.1

def allowAnonymizedExport (ownerMatches isDicom hashMatches deidVerified bytesChanged : Bool) : Bool :=
  ownerMatches && isDicom && hashMatches && deidVerified && bytesChanged

theorem anonymized_export_requires_verified_deid_and_owner
    (ownerMatches isDicom hashMatches deidVerified bytesChanged : Bool)
    (h : allowAnonymizedExport ownerMatches isDicom hashMatches deidVerified bytesChanged = true) :
    ownerMatches = true ∧ isDicom = true ∧ hashMatches = true ∧
      deidVerified = true ∧ bytesChanged = true := by
  unfold allowAnonymizedExport at h
  simp only [Bool.and_eq_true] at h
  exact ⟨h.1.1.1.1, h.1.1.1.2, h.1.1.2, h.1.2, h.2⟩

end Cv3ReportAudit

#print axioms Cv3ReportAudit.report_cross_study_rejected
#print axioms Cv3ReportAudit.report_cross_owner_or_author_rejected
#print axioms Cv3ReportAudit.saved_report_version_immutable_on_review_advance
#print axioms Cv3ReportAudit.accepted_frame_in_range
#print axioms Cv3ReportAudit.raster_nonzero_frame_rejected
#print axioms Cv3ReportAudit.out_of_range_frame_rejected
#print axioms Cv3ReportAudit.non_admin_role_change_denied
#print axioms Cv3ReportAudit.self_role_escalation_denied
#print axioms Cv3ReportAudit.audit_delete_always_denied
#print axioms Cv3ReportAudit.secret_or_raw_bytes_rejected_from_audit
#print axioms Cv3ReportAudit.hold_resolution_requires_held_state_and_reason
#print axioms Cv3ReportAudit.anonymized_export_requires_verified_deid_and_owner

end PacsRules
