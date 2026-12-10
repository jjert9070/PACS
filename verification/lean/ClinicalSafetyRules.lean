import Std

/- Clinical safety invariants for PACS core boundaries (IEC 62304 / ISO 14971 aligned).
   Exact integer and finite-state models only; not a proof of IEEE-754 arithmetic,
   pydicom binary decoding, Pillow/OpenCV internals, or live Firebase rule deployment. -/
namespace PacsRules

namespace ClinicalSafety

/-! ## H1. DICOM bit-alignment, LUT rejection, and LINEAR windowing with MONOCHROME1 -/

structure DicomDisplayInput where
  bitsAllocated : Int
  bitsStored : Int
  highBit : Int
  hasVoiLutSeq : Bool
  hasModalityLutSeq : Bool
  presLutIdentity : Bool
  voiLinear : Bool
  rescaleSlopeZero : Bool
  deriving DecidableEq, Repr

def acceptDicomDisplayInput (d : DicomDisplayInput) : Bool :=
  (d.bitsAllocated == 8 || d.bitsAllocated == 16) &&
  (1 ≤ d.bitsStored && d.bitsStored ≤ d.bitsAllocated) &&
  (0 ≤ d.highBit && d.highBit < d.bitsAllocated) &&
  (d.highBit == d.bitsStored - 1) &&
  !d.hasVoiLutSeq &&
  !d.hasModalityLutSeq &&
  d.presLutIdentity &&
  d.voiLinear &&
  !d.rescaleSlopeZero

theorem accepted_dicom_has_standard_bit_alignment (d : DicomDisplayInput)
    (h : acceptDicomDisplayInput d = true) :
    d.highBit + 1 = d.bitsStored ∧ d.bitsStored ≤ d.bitsAllocated ∧ d.rescaleSlopeZero = false := by
  unfold acceptDicomDisplayInput at h
  simp only [Bool.and_eq_true, Bool.or_eq_true, Bool.not_eq_true', decide_eq_true_eq,
    beq_iff_eq] at h
  obtain ⟨⟨⟨⟨⟨⟨⟨⟨_, hst⟩, _⟩, hhb⟩, _⟩, _⟩, _⟩, _⟩, hrz⟩ := h
  exact ⟨by omega, hst.2, hrz⟩

theorem lut_sequence_always_rejected (d : DicomDisplayInput)
    (h : d.hasVoiLutSeq = true ∨ d.hasModalityLutSeq = true) :
    acceptDicomDisplayInput d = false := by
  unfold acceptDicomDisplayInput
  rcases h with h1 | h2
  · simp [h1]
  · simp [h2]

theorem non_identity_presentation_lut_rejected (d : DicomDisplayInput)
    (h : d.presLutIdentity = false) :
    acceptDicomDisplayInput d = false := by
  unfold acceptDicomDisplayInput
  simp [h]

/- Exact integer-scaled DICOM PS3.3 C.11.2.1.2.1 LINEAR windowing for width > 1.
   Doubled coordinates represent c - 0.5 - (w - 1)/2 as lo = 2*c - w and
   c - 0.5 + (w - 1)/2 as hi = 2*c + w - 2, with span hi - lo = 2*(w - 1) > 0. -/
def linearWindow8 (x center width : Int) : Int :=
  let lo := 2 * center - width
  let hi := 2 * center + width - 2
  let span := 2 * (width - 1)
  if 2 * x ≤ lo then 0
  else if hi ≤ 2 * x then 255
  else ((2 * x - lo) * 255) / span

def monochromeDisplay (inverted : Bool) (v : Int) : Int :=
  if inverted then 255 - v else v

theorem linear_window_bounds (x center width : Int) (hw : 1 < width) :
    0 ≤ linearWindow8 x center width ∧ linearWindow8 x center width ≤ 255 := by
  unfold linearWindow8
  dsimp only
  split
  · omega
  · split
    · omega
    · next hlo hhi =>
      have hspan : 0 < 2 * (width - 1) := by omega
      have hnum_nonneg : 0 ≤ (2 * x - (2 * center - width)) * 255 := by omega
      have hnum_le : (2 * x - (2 * center - width)) * 255 ≤ 255 * (2 * (width - 1)) := by omega
      constructor
      · exact Int.ediv_nonneg hnum_nonneg (by omega)
      · exact (Int.ediv_le_iff_le_mul hspan).mpr (by omega)

theorem linear_window_monotone (x1 x2 center width : Int) (hw : 1 < width) (hle : x1 ≤ x2) :
    linearWindow8 x1 center width ≤ linearWindow8 x2 center width := by
  have hb1 := linear_window_bounds x1 center width hw
  have hb2 := linear_window_bounds x2 center width hw
  have hspan : 0 < 2 * (width - 1) := by omega
  by_cases h1lo : 2 * x1 ≤ 2 * center - width
  · have hv1 : linearWindow8 x1 center width = 0 := by simp [linearWindow8, h1lo]
    omega
  · by_cases h1hi : 2 * center + width - 2 ≤ 2 * x1
    · have h2lo : ¬ 2 * x2 ≤ 2 * center - width := by omega
      have h2hi : 2 * center + width - 2 ≤ 2 * x2 := by omega
      have hv1 : linearWindow8 x1 center width = 255 := by simp [linearWindow8, h1lo, h1hi]
      have hv2 : linearWindow8 x2 center width = 255 := by simp [linearWindow8, h2lo, h2hi]
      omega
    · have h2lo : ¬ 2 * x2 ≤ 2 * center - width := by omega
      by_cases h2hi : 2 * center + width - 2 ≤ 2 * x2
      · have hv2 : linearWindow8 x2 center width = 255 := by simp [linearWindow8, h2lo, h2hi]
        omega
      · have hv1 : linearWindow8 x1 center width =
            ((2 * x1 - (2 * center - width)) * 255) / (2 * (width - 1)) := by
          simp [linearWindow8, h1lo, h1hi]
        have hv2 : linearWindow8 x2 center width =
            ((2 * x2 - (2 * center - width)) * 255) / (2 * (width - 1)) := by
          simp [linearWindow8, h2lo, h2hi]
        rw [hv1, hv2]
        exact Int.ediv_le_ediv hspan (by omega)

theorem monochrome1_bounds (v : Int) (hv : 0 ≤ v ∧ v ≤ 255) :
    0 ≤ monochromeDisplay true v ∧ monochromeDisplay true v ≤ 255 := by
  simp [monochromeDisplay]
  omega

theorem monochrome1_antitone (x1 x2 center width : Int) (hw : 1 < width) (hle : x1 ≤ x2) :
    monochromeDisplay true (linearWindow8 x2 center width) ≤
      monochromeDisplay true (linearWindow8 x1 center width) := by
  have hm := linear_window_monotone x1 x2 center width hw hle
  simp [monochromeDisplay]
  omega

theorem monochrome1_involution (v : Int) :
    monochromeDisplay true (monochromeDisplay true v) = v := by
  simp [monochromeDisplay]
  omega

/-! ## H2. Display-to-original coordinate clamping and crop containment -/

def clampIndex (raw dim : Int) : Int :=
  min (max raw 0) (dim - 1)

def clampedOriginalPixel (rawU rawV cropLeft cropTop cropRight cropBottom : Int)
    (turns : Nat) (flipH flipV : Bool) : Int × Int :=
  let cropW := cropRight - cropLeft
  let cropH := cropBottom - cropTop
  let rotW := if turns % 2 == 1 then cropH else cropW
  let rotH := if turns % 2 == 1 then cropW else cropH
  let u0 := clampIndex rawU rotW
  let v0 := clampIndex rawV rotH
  let u1 := if flipH then rotW - 1 - u0 else u0
  let v1 := if flipV then rotH - 1 - v0 else v0
  let (u2, v2) :=
    match turns % 4 with
    | 1 => (v1, cropH - 1 - u1)
    | 2 => (cropW - 1 - u1, cropH - 1 - v1)
    | 3 => (cropW - 1 - v1, u1)
    | _ => (u1, v1)
  (cropLeft + u2, cropTop + v2)

theorem clamp_index_in_bounds (raw dim : Int) (hdim : 0 < dim) :
    0 ≤ clampIndex raw dim ∧ clampIndex raw dim < dim := by
  unfold clampIndex
  omega

theorem clamped_original_pixel_in_crop (rawU rawV cropLeft cropTop cropRight cropBottom : Int)
    (turns : Nat) (flipH flipV : Bool)
    (hw : cropLeft < cropRight) (hh : cropTop < cropBottom) :
    let p := clampedOriginalPixel rawU rawV cropLeft cropTop cropRight cropBottom turns flipH flipV
    cropLeft ≤ p.1 ∧ p.1 < cropRight ∧ cropTop ≤ p.2 ∧ p.2 < cropBottom := by
  unfold clampedOriginalPixel clampIndex
  have hmod : turns % 4 = 0 ∨ turns % 4 = 1 ∨ turns % 4 = 2 ∨ turns % 4 = 3 := by omega
  rcases hmod with h | h | h | h
  · have hp : turns % 2 = 0 := by omega
    cases flipH <;> cases flipV <;> simp [h, hp] <;> omega
  · have hp : turns % 2 = 1 := by omega
    cases flipH <;> cases flipV <;> simp [h, hp] <;> omega
  · have hp : turns % 2 = 0 := by omega
    cases flipH <;> cases flipV <;> simp [h, hp] <;> omega
  · have hp : turns % 2 = 1 := by omega
    cases flipH <;> cases flipV <;> simp [h, hp] <;> omega

/-! ## H3. Measurement calibration gating and metric invariants -/

inductive SourceFormat where
  | dicom
  | raster
  deriving DecidableEq, Repr

inductive SopClassKind where
  | ctOrMr
  | projection
  | other
  deriving DecidableEq, Repr

inductive CalibrationDecision where
  | verified
  | unverified
  | unsupported
  | mismatch
  | unsupportedFrame
  deriving DecidableEq, Repr

structure CalibrationInput where
  format : SourceFormat
  hasMetadata : Bool
  schemaValid : Bool
  sourceMatches : Bool
  dimsAreInts : Bool
  dimsMatch : Bool
  frameIsInt : Bool
  frameCount : Int
  spacingIsDict : Bool
  sopClass : SopClassKind
  spacingAbsent : Bool
  spacingPresent : Bool
  spacingCount : Nat
  allPositiveFinite : Bool
  deriving DecidableEq, Repr

def decideCalibration (c : CalibrationInput) : CalibrationDecision :=
  match c.format with
  | .raster => .unsupported
  | .dicom =>
    if !c.hasMetadata then .unverified
    else if !c.schemaValid || !c.sourceMatches || !c.dimsAreInts || !c.dimsMatch then .mismatch
    else if !c.frameIsInt then .mismatch
    else if c.frameCount != 1 then .unsupportedFrame
    else if !c.spacingIsDict then .mismatch
    else
      match c.sopClass with
      | .ctOrMr =>
        if c.spacingAbsent then .unverified
        else if c.spacingPresent && c.spacingCount == 2 && c.allPositiveFinite then .verified
        else .unverified
      | .projection => .unverified
      | .other => .unsupported

theorem non_int_metadata_rejected (c : CalibrationInput)
    (hfmt : c.format = .dicom) (hmeta : c.hasMetadata = true)
    (hbad : c.dimsAreInts = false ∨ c.frameIsInt = false) :
    decideCalibration c = .mismatch := by
  unfold decideCalibration
  rcases hbad with h1 | h2
  · simp [hfmt, hmeta, h1]
  · by_cases hpre : (!c.schemaValid || !c.sourceMatches || !c.dimsAreInts || !c.dimsMatch) = true
    · simp [hfmt, hmeta, hpre]
    · simp [hfmt, hmeta, hpre, h2]

theorem malformed_spacing_never_verified (c : CalibrationInput)
    (hbad : c.spacingCount ≠ 2 ∨ c.allPositiveFinite = false) :
    decideCalibration c ≠ .verified := by
  unfold decideCalibration
  cases hf : c.format <;> simp only []
  · by_cases hm : c.hasMetadata = true
    · simp only [hm, Bool.not_true, Bool.false_eq_true, ↓reduceIte]
      split
      · simp
      · split
        · simp
        · split
          · simp
          · split
            · simp
            · cases hsop : c.sopClass <;> simp only []
              · split
                · simp
                · rcases hbad with hcnt | hpos
                  · simp [hcnt]
                  · simp [hpos]
              · simp
              · simp
    · simp [hm]
  · simp

theorem projection_or_raster_never_verified (c : CalibrationInput)
    (h : c.format = .raster ∨ c.sopClass = .projection) :
    decideCalibration c ≠ .verified := by
  unfold decideCalibration
  rcases h with hr | hp
  · simp [hr]
  · cases hf : c.format <;> simp only [hp]
    · split <;> try simp
      split <;> try simp
      split <;> try simp
      split <;> try simp
      split <;> simp
    · simp

theorem verified_requires_ct_mr_valid_pair (c : CalibrationInput)
    (h : decideCalibration c = .verified) :
    c.format = .dicom ∧ c.sopClass = .ctOrMr ∧ c.dimsAreInts = true ∧ c.frameIsInt = true ∧
      c.frameCount = 1 ∧ c.spacingCount = 2 ∧ c.allPositiveFinite = true := by
  unfold decideCalibration at h
  cases hf : c.format <;> simp only [hf] at h
  · cases hm : c.hasMetadata <;> simp only [hm, Bool.not_false, Bool.not_true, Bool.false_eq_true, ↓reduceIte] at h
    · cases h
    · split at h
      · cases h
      · next h2 =>
        split at h
        · cases h
        · next h3 =>
          split at h
          · cases h
          · next h4 =>
            split at h
            · cases h
            · next h5 =>
              cases hsop : c.sopClass <;> simp only [hsop] at h
              · split at h
                · cases h
                · split at h
                  · next h6 =>
                    simp only [Bool.and_eq_true, Bool.or_eq_true, Bool.not_eq_true',
                      Bool.not_eq_false, bne_iff_ne, beq_iff_eq, not_or] at h2 h3 h4 h5 h6
                    exact ⟨rfl, rfl, h2.1.2, h3, by omega, h6.1.2, h6.2⟩
                  · cases h
              · cases h
              · cases h
  · cases h

def linePixelDistSq (x1 y1 x2 y2 : Int) : Int :=
  (x2 - x1) * (x2 - x1) + (y2 - y1) * (y2 - y1)

def linePhysDistSq (x1 y1 x2 y2 colSp rowSp : Int) : Int :=
  ((x2 - x1) * colSp) * ((x2 - x1) * colSp) + ((y2 - y1) * rowSp) * ((y2 - y1) * rowSp)

def rectPixelArea (left top right bottom : Int) : Int :=
  (right - left) * (bottom - top)

def rectPhysArea (left top right bottom colSp rowSp : Int) : Int :=
  rectPixelArea left top right bottom * colSp * rowSp

theorem line_dist_sq_symmetric (x1 y1 x2 y2 colSp rowSp : Int) :
    linePixelDistSq x1 y1 x2 y2 = linePixelDistSq x2 y2 x1 y1 ∧
    linePhysDistSq x1 y1 x2 y2 colSp rowSp = linePhysDistSq x2 y2 x1 y1 colSp rowSp := by
  unfold linePixelDistSq linePhysDistSq
  have hx : x2 - x1 = -(x1 - x2) := by omega
  have hy : y2 - y1 = -(y1 - y2) := by omega
  constructor
  · rw [hx, hy, Int.neg_mul_neg, Int.neg_mul_neg]
  · rw [hx, hy]
    simp only [Int.neg_mul, Int.mul_neg, Int.neg_neg]

private theorem sq_pos_of_ne_zero (a : Int) (h : a ≠ 0) : 0 < a * a := by
  by_cases hp : 0 < a
  · exact Int.mul_pos hp hp
  · have hn : 0 < -a := by omega
    rw [← Int.neg_mul_neg]
    exact Int.mul_pos hn hn

private theorem sq_nonneg (a : Int) : 0 ≤ a * a := by
  by_cases h : a = 0
  · simp [h]
  · exact Int.le_of_lt (sq_pos_of_ne_zero a h)

theorem distinct_points_positive_dist (x1 y1 x2 y2 colSp rowSp : Int)
    (hne : x1 ≠ x2 ∨ y1 ≠ y2) (hcol : 0 < colSp) (hrow : 0 < rowSp) :
    0 < linePixelDistSq x1 y1 x2 y2 ∧ 0 < linePhysDistSq x1 y1 x2 y2 colSp rowSp := by
  unfold linePixelDistSq linePhysDistSq
  rcases hne with hx | hy
  · have hdx : x2 - x1 ≠ 0 := by omega
    have hpx := sq_pos_of_ne_zero (x2 - x1) hdx
    have hpy := sq_nonneg (y2 - y1)
    have hdxm : (x2 - x1) * colSp ≠ 0 := Int.mul_ne_zero hdx (by omega)
    have hmx := sq_pos_of_ne_zero ((x2 - x1) * colSp) hdxm
    have hmy := sq_nonneg ((y2 - y1) * rowSp)
    omega
  · have hdy : y2 - y1 ≠ 0 := by omega
    have hpx := sq_nonneg (x2 - x1)
    have hpy := sq_pos_of_ne_zero (y2 - y1) hdy
    have hdym : (y2 - y1) * rowSp ≠ 0 := Int.mul_ne_zero hdy (by omega)
    have hmx := sq_nonneg ((x2 - x1) * colSp)
    have hmy := sq_pos_of_ne_zero ((y2 - y1) * rowSp) hdym
    omega

theorem valid_rect_positive_area (left top right bottom colSp rowSp : Int)
    (hw : left < right) (hh : top < bottom) (hcol : 0 < colSp) (hrow : 0 < rowSp) :
    0 < rectPixelArea left top right bottom ∧ 0 < rectPhysArea left top right bottom colSp rowSp := by
  unfold rectPhysArea rectPixelArea
  have harea : 0 < (right - left) * (bottom - top) := Int.mul_pos (by omega) (by omega)
  constructor
  · exact harea
  · exact Int.mul_pos (Int.mul_pos harea hcol) hrow

/-! ## H4. Review load fail-closed isolation -/

inductive HeadRead where
  | ok
  | notFound
  | remoteFailure
  deriving DecidableEq, Repr

inductive SourceOpen where
  | ok
  | originalUnavailable
  | sourceMismatch
  | remoteFailure
  deriving DecidableEq, Repr

inductive ResultOpen where
  | ok
  | resultUnavailable
  deriving DecidableEq, Repr

inductive LoadStatus where
  | ok
  | invalidInput
  | notFound
  | remoteFailure
  | originalUnavailable
  | sourceMismatch
  | resultUnavailable
  deriving DecidableEq, Repr

structure LoadOutcome where
  status : LoadStatus
  exposesSource : Bool
  exposesProcessing : Bool
  deriving DecidableEq, Repr

def loadReviewModel (validId : Bool) (head : HeadRead) (snapshotValid : Bool)
    (src : SourceOpen) (hasProcessing : Bool) (res : ResultOpen) : LoadOutcome :=
  if !validId then ⟨.invalidInput, false, false⟩
  else
    match head with
    | .notFound => ⟨.notFound, false, false⟩
    | .remoteFailure => ⟨.remoteFailure, false, false⟩
    | .ok =>
      if !snapshotValid then ⟨.remoteFailure, false, false⟩
      else
        match src with
        | .originalUnavailable => ⟨.originalUnavailable, false, false⟩
        | .sourceMismatch => ⟨.sourceMismatch, false, false⟩
        | .remoteFailure => ⟨.remoteFailure, false, false⟩
        | .ok =>
          if !hasProcessing then ⟨.ok, true, false⟩
          else
            match res with
            | .ok => ⟨.ok, true, true⟩
            | .resultUnavailable => ⟨.resultUnavailable, false, false⟩

theorem load_non_ok_never_exposes_source_or_processing
    (validId : Bool) (head : HeadRead) (snapshotValid : Bool)
    (src : SourceOpen) (hasProcessing : Bool) (res : ResultOpen) :
    let out := loadReviewModel validId head snapshotValid src hasProcessing res
    out.status ≠ .ok → out.exposesSource = false ∧ out.exposesProcessing = false := by
  cases validId <;> cases head <;> cases snapshotValid <;> cases src <;> cases hasProcessing <;> cases res <;> decide

theorem load_original_missing_distinguished_from_not_found
    (hasProcessing : Bool) (res : ResultOpen) :
    (loadReviewModel true .ok true .originalUnavailable hasProcessing res).status = .originalUnavailable := by
  cases hasProcessing <;> cases res <;> decide

theorem load_result_missing_distinguished_from_original_missing :
    (loadReviewModel true .ok true .ok true .resultUnavailable).status = .resultUnavailable := by
  decide

/-! ## H5. Firestore rules authorization, immutability, and UTF-8 client size parity -/

structure ReviewRuleCheck where
  authPresent : Bool
  authMatchesPath : Bool
  ownerMatchesPath : Bool
  isUpdate : Bool
  oldRevision : Nat
  newRevision : Nat
  sourceRefUnchanged : Bool
  versionNotExists : Bool
  versionMatchesHead : Bool
  snapshotChars : Nat
  sourceRefChars : Nat
  deriving DecidableEq, Repr

def allowReviewWrite (r : ReviewRuleCheck) : Bool :=
  r.authPresent &&
  r.authMatchesPath &&
  r.ownerMatchesPath &&
  (0 < r.newRevision) &&
  (r.snapshotChars ≤ 60000) &&
  (r.sourceRefChars ≤ 4096) &&
  r.versionNotExists &&
  r.versionMatchesHead &&
  (if r.isUpdate then (r.newRevision == r.oldRevision + 1) && r.sourceRefUnchanged
   else r.newRevision == 1)

theorem cross_owner_review_write_denied (r : ReviewRuleCheck) (h : r.authMatchesPath = false) :
    allowReviewWrite r = false := by
  unfold allowReviewWrite
  simp [h]

theorem unauthenticated_review_write_denied (r : ReviewRuleCheck) (h : r.authPresent = false) :
    allowReviewWrite r = false := by
  unfold allowReviewWrite
  simp [h]

theorem review_update_requires_monotonic_revision_and_same_source (r : ReviewRuleCheck)
    (hupd : r.isUpdate = true) (hallow : allowReviewWrite r = true) :
    r.newRevision = r.oldRevision + 1 ∧ r.sourceRefUnchanged = true := by
  unfold allowReviewWrite at hallow
  simp only [hupd, ↓reduceIte, Bool.and_eq_true, decide_eq_true_eq, beq_iff_eq] at hallow
  exact ⟨hallow.2.1, hallow.2.2⟩

theorem review_write_requires_paired_immutable_version (r : ReviewRuleCheck)
    (hallow : allowReviewWrite r = true) :
    r.versionNotExists = true ∧ r.versionMatchesHead = true := by
  unfold allowReviewWrite at hallow
  simp only [Bool.and_eq_true] at hallow
  exact ⟨hallow.1.1.2, hallow.1.2⟩

def clientReviewBudgetOk (snapshotUtf8Bytes sourceRefUtf8Bytes : Nat) : Bool :=
  decide (snapshotUtf8Bytes ≤ 60000) && decide (sourceRefUtf8Bytes ≤ 4096)

theorem client_utf8_budget_satisfies_firestore_rules
    (snapshotChars snapshotUtf8Bytes sourceRefChars sourceRefUtf8Bytes : Nat)
    (hSnap : snapshotChars ≤ snapshotUtf8Bytes)
    (hRef : sourceRefChars ≤ sourceRefUtf8Bytes)
    (hok : clientReviewBudgetOk snapshotUtf8Bytes sourceRefUtf8Bytes = true) :
    snapshotChars ≤ 60000 ∧ sourceRefChars ≤ 4096 := by
  unfold clientReviewBudgetOk at hok
  simp only [Bool.and_eq_true, decide_eq_true_eq] at hok
  omega

end ClinicalSafety

#print axioms ClinicalSafety.accepted_dicom_has_standard_bit_alignment
#print axioms ClinicalSafety.lut_sequence_always_rejected
#print axioms ClinicalSafety.non_identity_presentation_lut_rejected
#print axioms ClinicalSafety.linear_window_bounds
#print axioms ClinicalSafety.linear_window_monotone
#print axioms ClinicalSafety.monochrome1_bounds
#print axioms ClinicalSafety.monochrome1_antitone
#print axioms ClinicalSafety.monochrome1_involution
#print axioms ClinicalSafety.clamp_index_in_bounds
#print axioms ClinicalSafety.clamped_original_pixel_in_crop
#print axioms ClinicalSafety.non_int_metadata_rejected
#print axioms ClinicalSafety.malformed_spacing_never_verified
#print axioms ClinicalSafety.projection_or_raster_never_verified
#print axioms ClinicalSafety.verified_requires_ct_mr_valid_pair
#print axioms ClinicalSafety.line_dist_sq_symmetric
#print axioms ClinicalSafety.distinct_points_positive_dist
#print axioms ClinicalSafety.valid_rect_positive_area
#print axioms ClinicalSafety.load_non_ok_never_exposes_source_or_processing
#print axioms ClinicalSafety.load_original_missing_distinguished_from_not_found
#print axioms ClinicalSafety.load_result_missing_distinguished_from_original_missing
#print axioms ClinicalSafety.cross_owner_review_write_denied
#print axioms ClinicalSafety.unauthenticated_review_write_denied
#print axioms ClinicalSafety.review_update_requires_monotonic_revision_and_same_source
#print axioms ClinicalSafety.review_write_requires_paired_immutable_version
#print axioms ClinicalSafety.client_utf8_budget_satisfies_firestore_rules

end PacsRules
