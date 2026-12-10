import Std

/- BC 3rd-round integration (intergrationBCv3) formal invariants:
   - VTK.js vtkImageData flat-index bounds, injectivity, and column-major affine equivalence
   - Multi-frame DICOM BC handoff gating and unverified physical spacing rule
   - B dicom_anonymize <-> C anonymize_export BurnedInAnnotation and audit safety
   - VTK 2D WebGL-fallback outside-volume masking
   Pure integer/boolean logic models; not proofs of runtime I/O or live WebGL rendering. -/
namespace PacsRules

namespace BCv3Integration

/-! ## 1. VTK.js vtkImageData flat-index bijection and affine equivalence -/

def vtkFlatIndex (nx ny i j k : Nat) : Nat :=
  j + nx * (i + ny * k)

theorem vtk_flat_index_in_bounds (nx ny nz i j k : Nat)
    (hj : j < nx) (hi : i < ny) (hk : k < nz) :
    vtkFlatIndex nx ny i j k < nx * ny * nz := by
  unfold vtkFlatIndex
  have h1 : i + ny * k < ny * nz := by
    have hk1 : k + 1 ≤ nz := hk
    have hmul : ny * (k + 1) ≤ ny * nz := Nat.mul_le_mul_left ny hk1
    have hexp : ny * (k + 1) = ny * k + ny := Nat.mul_succ ny k
    omega
  have h2 : i + ny * k + 1 ≤ ny * nz := h1
  have h3 : nx * (i + ny * k + 1) ≤ nx * (ny * nz) := Nat.mul_le_mul_left nx h2
  have h4 : nx * (i + ny * k + 1) = nx * (i + ny * k) + nx := Nat.mul_succ nx (i + ny * k)
  have h5 : nx * (ny * nz) = nx * ny * nz := (Nat.mul_assoc nx ny nz).symm
  omega

theorem vtk_flat_index_injective (nx ny i1 j1 k1 i2 j2 k2 : Nat)
    (hj1 : j1 < nx) (hj2 : j2 < nx) (hi1 : i1 < ny) (hi2 : i2 < ny)
    (heq : vtkFlatIndex nx ny i1 j1 k1 = vtkFlatIndex nx ny i2 j2 k2) :
    k1 = k2 ∧ i1 = i2 ∧ j1 = j2 := by
  unfold vtkFlatIndex at heq
  have hnx : 0 < nx := Nat.lt_of_le_of_lt (Nat.zero_le j1) hj1
  have hny : 0 < ny := Nat.lt_of_le_of_lt (Nat.zero_le i1) hi1
  have hmod1 : (j1 + nx * (i1 + ny * k1)) % nx = j1 := by
    rw [Nat.add_mul_mod_self_left, Nat.mod_eq_of_lt hj1]
  have hmod2 : (j2 + nx * (i2 + ny * k2)) % nx = j2 := by
    rw [Nat.add_mul_mod_self_left, Nat.mod_eq_of_lt hj2]
  have hj : j1 = j2 := by rw [← hmod1, heq, hmod2]
  have hdiv1 : (j1 + nx * (i1 + ny * k1)) / nx = i1 + ny * k1 := by
    rw [Nat.add_mul_div_left _ _ hnx, Nat.div_eq_of_lt hj1, Nat.zero_add]
  have hdiv2 : (j2 + nx * (i2 + ny * k2)) / nx = i2 + ny * k2 := by
    rw [Nat.add_mul_div_left _ _ hnx, Nat.div_eq_of_lt hj2, Nat.zero_add]
  have hik : i1 + ny * k1 = i2 + ny * k2 := by rw [← hdiv1, heq, hdiv2]
  have himod1 : (i1 + ny * k1) % ny = i1 := by
    rw [Nat.add_mul_mod_self_left, Nat.mod_eq_of_lt hi1]
  have himod2 : (i2 + ny * k2) % ny = i2 := by
    rw [Nat.add_mul_mod_self_left, Nat.mod_eq_of_lt hi2]
  have hi : i1 = i2 := by rw [← himod1, hik, himod2]
  have hkdiv1 : (i1 + ny * k1) / ny = k1 := by
    rw [Nat.add_mul_div_left _ _ hny, Nat.div_eq_of_lt hi1, Nat.zero_add]
  have hkdiv2 : (i2 + ny * k2) / ny = k2 := by
    rw [Nat.add_mul_div_left _ _ hny, Nat.div_eq_of_lt hi2, Nat.zero_add]
  have hk : k1 = k2 := by rw [← hkdiv1, hik, hkdiv2]
  exact ⟨hk, hi, hj⟩

/- Column-major VTK indexToWorld(j, i, k) equals mpr_volume.Volume.affine() @ [k, i, j, 1]. -/
def vtkWorldCoord (origin dc dr dz rowDir colDir normal j i k : Int) : Int :=
  origin + j * dc * rowDir + i * dr * colDir + k * dz * normal

def volumeAffineCoord (origin dz dr dc normal colDir rowDir k i j : Int) : Int :=
  origin + k * dz * normal + i * dr * colDir + j * dc * rowDir

theorem vtk_index_to_world_eq_volume_affine
    (origin dz dr dc rowDir colDir normal k i j : Int) :
    vtkWorldCoord origin dc dr dz rowDir colDir normal j i k =
      volumeAffineCoord origin dz dr dc normal colDir rowDir k i j := by
  unfold vtkWorldCoord volumeAffineCoord
  omega

/-! ## 2. Multi-frame BC handoff and calibration status -/

def acceptBCMultiframe (isDicom : Bool) (frameIndex frameCount : Int) : Bool :=
  isDicom && (0 ≤ frameIndex) && (frameIndex < frameCount)

theorem multiframe_measurement_requires_valid_frame (isDicom : Bool) (frameIndex frameCount : Int)
    (h : acceptBCMultiframe isDicom frameIndex frameCount = true) :
    isDicom = true ∧ 0 ≤ frameIndex ∧ frameIndex < frameCount := by
  unfold acceptBCMultiframe at h
  simp only [Bool.and_eq_true, decide_eq_true_eq] at h
  exact ⟨h.1.1, h.1.2, h.2⟩

inductive CalibrationStatus where
  | verified
  | unverified
  | unsupported
  deriving DecidableEq, Repr

def bcMultiframeCalibrationStatus (frameCount : Nat) (isCtOrMr : Bool) (spacingValid : Bool) : CalibrationStatus :=
  if frameCount > 1 then
    if isCtOrMr then .unverified else .unsupported
  else if isCtOrMr && spacingValid then .verified
  else if isCtOrMr then .unverified
  else .unsupported

theorem multiframe_ct_mr_never_claims_verified_mm (frameCount : Nat) (isCtOrMr spacingValid : Bool)
    (hmf : frameCount > 1) :
    bcMultiframeCalibrationStatus frameCount isCtOrMr spacingValid ≠ .verified := by
  unfold bcMultiframeCalibrationStatus
  simp [hmf]
  cases isCtOrMr <;> simp

/-! ## 3. B dicom_anonymize <-> C anonymize_export safety -/

def allowBCAnonymizedExport
    (ownerMatches hashMatches pixelDataUnchanged burnedInYes bytesChanged : Bool) : Bool :=
  ownerMatches && hashMatches && pixelDataUnchanged && !burnedInYes && bytesChanged

theorem burned_in_yes_always_rejected
    (ownerMatches hashMatches pixelDataUnchanged bytesChanged : Bool) :
    allowBCAnonymizedExport ownerMatches hashMatches pixelDataUnchanged true bytesChanged = false := by
  unfold allowBCAnonymizedExport
  simp

def requiresVisualReview (burnedInExplicitNo : Bool) : Bool :=
  !burnedInExplicitNo

theorem unrecorded_burned_in_requires_visual_review :
    requiresVisualReview false = true := rfl

theorem export_requires_owner_hash_and_pixel_preservation
    (ownerMatches hashMatches pixelDataUnchanged burnedInYes bytesChanged : Bool)
    (h : allowBCAnonymizedExport ownerMatches hashMatches pixelDataUnchanged burnedInYes bytesChanged = true) :
    ownerMatches = true ∧ hashMatches = true ∧ pixelDataUnchanged = true ∧
      burnedInYes = false ∧ bytesChanged = true := by
  unfold allowBCAnonymizedExport at h
  simp only [Bool.and_eq_true, Bool.not_eq_true'] at h
  exact ⟨h.1.1.1.1, h.1.1.1.2, h.1.1.2, h.1.2, h.2⟩

def acceptExportAudit (hasSalt hasPhi : Bool) : Bool :=
  !hasSalt && !hasPhi

theorem audit_log_never_records_salt_or_phi (hasSalt hasPhi : Bool)
    (h : acceptExportAudit hasSalt hasPhi = true) :
    hasSalt = false ∧ hasPhi = false := by
  unfold acceptExportAudit at h
  simp only [Bool.and_eq_true, Bool.not_eq_true'] at h
  exact h

/-! ## 4. VTK 2D WebGL-fallback outside-volume masking -/

def fallbackPixel (inside : Bool) (displayValue : Nat) : Nat :=
  if inside then displayValue else 0

theorem outside_volume_sample_maps_to_black (displayValue : Nat) :
    fallbackPixel false displayValue = 0 := rfl

end BCv3Integration

#print axioms BCv3Integration.vtk_flat_index_in_bounds
#print axioms BCv3Integration.vtk_flat_index_injective
#print axioms BCv3Integration.vtk_index_to_world_eq_volume_affine
#print axioms BCv3Integration.multiframe_measurement_requires_valid_frame
#print axioms BCv3Integration.multiframe_ct_mr_never_claims_verified_mm
#print axioms BCv3Integration.burned_in_yes_always_rejected
#print axioms BCv3Integration.unrecorded_burned_in_requires_visual_review
#print axioms BCv3Integration.export_requires_owner_hash_and_pixel_preservation
#print axioms BCv3Integration.audit_log_never_records_salt_or_phi
#print axioms BCv3Integration.outside_volume_sample_maps_to_black

end PacsRules
