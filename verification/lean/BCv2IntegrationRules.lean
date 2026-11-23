import Std

/- Formal integration model for B (measurement_tools, processing_compat) and
   C (review_store) based on design sections UC04, 9.2, 12.4, AT05, AT16.

   Scope of this Lean model (B28):
   - Proved here: calibration-to-physical-unit gating, anisotropic axis-order
     distinction (PixelSpacing = [row, column]), rectangle positive-area lower
     bound, P03 sameConditions gating, and C save/reload compatibility & B
     measurement re-verification gating.
   - Checked by Python correspondence tests (test_lean_bc_v2.py): exact agreement
     between these decision rules and measurement_tools.py, processing_compat.py,
     and review_store.py, plus B25 save/reload preservation of coordinates,
     measurements, calibration evidence, and processing environment.
   - Outside this proof: IEEE-754 floating-point rounding, DICOM byte parsing,
     real Firestore rules execution, and A browser UI rendering. -/
namespace PacsRules.BCv2

inductive CalibrationStatus where
  | verified
  | unverified
  | unsupported
  deriving DecidableEq

inductive MeasurementKind where
  | line
  | rectangle
  deriving DecidableEq

inductive PhysicalUnit where
  | mm
  | mm2
  deriving DecidableEq

/-- Design UC04 / AT05: physical unit is emitted ONLY when calibration is verified. -/
def physicalUnit (status : CalibrationStatus) (kind : MeasurementKind) : Option PhysicalUnit :=
  match status, kind with
  | .verified, .line => some .mm
  | .verified, .rectangle => some .mm2
  | _, _ => none

theorem unverified_or_unsupported_never_emits_physical_unit
    (status : CalibrationStatus) (kind : MeasurementKind) (h : status ≠ .verified) :
    physicalUnit status kind = none := by
  cases status <;> cases kind <;> simp_all [physicalUnit]

theorem physical_unit_implies_verified
    (status : CalibrationStatus) (kind : MeasurementKind) (u : PhysicalUnit)
    (h : physicalUnit status kind = some u) :
    status = .verified := by
  cases status <;> cases kind <;> simp [physicalUnit] at h
  · rfl
  · rfl

/-- Design UC04 / B15: end-exclusive rectangle bounds always yield area >= 1. -/
def rectArea (l t r b : Nat) : Nat := (r - l) * (b - t)

theorem valid_rect_area_positive (l t r b : Nat) (hx : l < r) (hy : t < b) :
    1 ≤ rectArea l t r b := by
  have h1 : 1 ≤ r - l := Nat.sub_pos_of_lt hx
  have h2 : 1 ≤ b - t := Nat.sub_pos_of_lt hy
  have hmul : 1 * 1 ≤ (r - l) * (b - t) := Nat.mul_le_mul h1 h2
  simpa [rectArea] using hmul

theorem single_pixel_rect_area (x y : Nat) :
    rectArea x y (x + 1) (y + 1) = 1 := by
  simp [rectArea]

/-- DICOM PixelSpacing is (rowSpacing, columnSpacing): dx scales by colSpacing, dy by rowSpacing. -/
def scaledLengthSq (dx dy rowSpacing colSpacing : Nat) : Nat :=
  (dx * colSpacing) * (dx * colSpacing) + (dy * rowSpacing) * (dy * rowSpacing)

theorem horizontal_line_uses_column_spacing (dx rowSpacing colSpacing : Nat) :
    scaledLengthSq dx 0 rowSpacing colSpacing = (dx * colSpacing) * (dx * colSpacing) := by
  simp [scaledLengthSq]

theorem vertical_line_uses_row_spacing (dy rowSpacing colSpacing : Nat) :
    scaledLengthSq 0 dy rowSpacing colSpacing = (dy * rowSpacing) * (dy * rowSpacing) := by
  simp [scaledLengthSq]

/-- P03 processing compatibility and environment status (Design 12.4 / AT16). -/
inductive CompatStatus where
  | supported
  | unknownAlgorithm
  | unsupportedVersion
  | invalidParameters
  deriving DecidableEq

inductive EnvStatus where
  | same
  | changed
  | missing
  | notChecked
  deriving DecidableEq

def sameConditions (compat : CompatStatus) (env : EnvStatus) : Bool :=
  (compat == .supported) && (env == .same)

theorem unknown_or_missing_env_never_same_conditions (compat : CompatStatus) (env : EnvStatus)
    (h : env ≠ .same) :
    sameConditions compat env = false := by
  cases compat <;> cases env <;> simp_all [sameConditions]

theorem unsupported_compat_never_same_conditions (compat : CompatStatus) (env : EnvStatus)
    (h : compat ≠ .supported) :
    sameConditions compat env = false := by
  cases compat <;> cases env <;> simp_all [sameConditions]

/-- C save_review processing compatibility gate (review_store._check_new_processing). -/
def allowProcessingSave (hasProcessing : Bool) (sameAsPrevious : Bool)
    (compat : CompatStatus) : Bool :=
  !hasProcessing || sameAsPrevious || (compat == .supported)

theorem new_unsupported_processing_is_rejected (compat : CompatStatus) (h : compat ≠ .supported) :
    allowProcessingSave true false compat = false := by
  cases compat <;> simp_all [allowProcessingSave]

theorem unchanged_previous_processing_remains_savable (compat : CompatStatus) :
    allowProcessingSave true true compat = true := by
  simp [allowProcessingSave]

theorem no_processing_always_passes_compat_gate (sameAsPrevious : Bool) (compat : CompatStatus) :
    allowProcessingSave false sameAsPrevious compat = true := by
  simp [allowProcessingSave]

/-- Combined BC save gate: both B measurement re-verification and C processing gate must pass. -/
def allowBCSave (hasProcessing sameAsPrevious : Bool) (compat : CompatStatus)
    (annotationsVerified : Bool) : Bool :=
  allowProcessingSave hasProcessing sameAsPrevious compat && annotationsVerified

theorem forged_measurement_always_blocks_save (hasProcessing sameAsPrevious : Bool)
    (compat : CompatStatus) :
    allowBCSave hasProcessing sameAsPrevious compat false = false := by
  simp [allowBCSave]

theorem accepted_bc_save_requires_verified_annotations (hasProcessing sameAsPrevious : Bool)
    (compat : CompatStatus) (annotationsVerified : Bool)
    (h : allowBCSave hasProcessing sameAsPrevious compat annotationsVerified = true) :
    annotationsVerified = true := by
  cases annotationsVerified <;> simp [allowBCSave] at h
  rfl

#print axioms unverified_or_unsupported_never_emits_physical_unit
#print axioms physical_unit_implies_verified
#print axioms valid_rect_area_positive
#print axioms single_pixel_rect_area
#print axioms horizontal_line_uses_column_spacing
#print axioms vertical_line_uses_row_spacing
#print axioms unknown_or_missing_env_never_same_conditions
#print axioms unsupported_compat_never_same_conditions
#print axioms new_unsupported_processing_is_rejected
#print axioms unchanged_previous_processing_remains_savable
#print axioms no_processing_always_passes_compat_gate
#print axioms forged_measurement_always_blocks_save
#print axioms accepted_bc_save_requires_verified_annotations

end PacsRules.BCv2
