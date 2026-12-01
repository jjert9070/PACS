"""De-identified DICOM and PNG export from a copy of the original (#49 B-D06).

Allowlist method: a new dataset receives only the pixel, size, geometry and display attributes listed
below. Everything else, including private tags, sequences, overlays, dates, names, institutions and
free text, is never copied. Patient ID and name become a caller-given pseudonym; Study, Series, SOP
Instance and Frame of Reference UIDs become new 2.25 UIDs derived with a secret salt (the same salt
keeps a series consistent across files; without the salt the original UID cannot be recomputed).

The original bytes are never modified. Pixel data is copied byte for byte, so text burned into the
pixels is NOT removed: BurnedInAnnotation "YES" is refused and an unrecorded value is reported for
visual review.
"""

from dataclasses import dataclass
from hashlib import sha256
import hmac
from io import BytesIO
import re

from PIL import Image
from pydicom import dcmread
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.filewriter import dcmwrite
from pydicom.uid import PYDICOM_IMPLEMENTATION_UID

from src.pacs.domains.dicom.dicom_input import DicomImport, DicomInvalidValueError, DicomUnsupportedError, read_dicom_frame

ANONYMIZE_METHOD = "pacs_b_dicom_allowlist_v1"
DEFAULT_ISSUER = "PACS-EDU-DEID"

# Attributes copied unchanged: pixels and their encoding, size, display and in-plane geometry.
KEEP = (
    "SOPClassUID", "Modality", "BodyPartExamined", "ImageType", "PatientPosition",
    "SamplesPerPixel", "PhotometricInterpretation", "PlanarConfiguration", "Rows", "Columns",
    "BitsAllocated", "BitsStored", "HighBit", "PixelRepresentation", "NumberOfFrames",
    "RescaleSlope", "RescaleIntercept", "RescaleType", "WindowCenter", "WindowWidth",
    "VOILUTFunction", "PresentationLUTShape", "PixelAspectRatio",
    "LossyImageCompression", "LossyImageCompressionRatio", "LossyImageCompressionMethod",
    "PixelSpacing", "ImagerPixelSpacing", "PixelSpacingCalibrationType",
    "ImageOrientationPatient", "ImagePositionPatient", "SliceThickness", "SpacingBetweenSlices",
    "SliceLocation", "InstanceNumber", "SeriesNumber", "BurnedInAnnotation",
)
REPLACED_UIDS = ("StudyInstanceUID", "SeriesInstanceUID", "SOPInstanceUID", "FrameOfReferenceUID")
# Checked on the output (never copied, so this is a guard against a future allowlist mistake).
IDENTIFYING = (
    "PatientName", "PatientBirthDate", "PatientBirthTime", "PatientSex", "PatientAge", "PatientAddress",
    "PatientTelephoneNumbers", "OtherPatientIDs", "OtherPatientNames", "OtherPatientIDsSequence",
    "PatientMotherBirthName", "MilitaryRank", "EthnicGroup", "PatientComments",
    "InstitutionName", "InstitutionAddress", "InstitutionalDepartmentName", "StationName",
    "ReferringPhysicianName", "PerformingPhysicianName", "OperatorsName", "PhysiciansOfRecord",
    "NameOfPhysiciansReadingStudy", "RequestingPhysician", "AccessionNumber", "StudyID",
    "StudyDate", "StudyTime", "SeriesDate", "SeriesTime", "AcquisitionDate", "AcquisitionTime",
    "ContentDate", "ContentTime", "AcquisitionDateTime", "InstanceCreationDate", "InstanceCreationTime",
    "StudyDescription", "SeriesDescription", "ImageComments", "RequestAttributesSequence",
    "DeviceSerialNumber", "ReferencedPatientSequence",
)
_PSEUDONYM = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


@dataclass(frozen=True)
class AnonymizedDicom:
    data: bytes        # the de-identified DICOM Part 10 file
    report: dict       # what was kept and replaced; never contains original identifiers


def derived_uid(original_uid: str, salt: bytes) -> str:
    """Keyed 2.25 UID: the same (UID, salt) always maps to the same new UID; the salt is the secret."""
    digest = hmac.new(salt, original_uid.encode("ascii"), sha256).digest()
    return "2.25." + str(int.from_bytes(digest[:16], "big"))


def _check_inputs(pseudonym: str, issuer: str, salt: bytes) -> None:
    if not isinstance(pseudonym, str) or not _PSEUDONYM.fullmatch(pseudonym):
        raise DicomInvalidValueError("가명 ID는 영문·숫자로 시작하는 64자 이하의 영문·숫자·. _ -여야 합니다.")
    if not isinstance(issuer, str) or not _PSEUDONYM.fullmatch(issuer):
        raise DicomInvalidValueError("발급 주체는 영문·숫자로 시작하는 64자 이하의 영문·숫자·. _ -여야 합니다.")
    if not isinstance(salt, bytes) or len(salt) < 16:
        raise DicomInvalidValueError("UID 변환 salt는 16바이트 이상의 bytes여야 합니다.")


def anonymize_dicom(data: bytes, *, pseudonym: str, salt: bytes, issuer: str = DEFAULT_ISSUER,
                    name: str = "export.dcm") -> AnonymizedDicom:
    """Return a de-identified copy of a supported DICOM file. The input bytes are not changed."""
    _check_inputs(pseudonym, issuer, salt)
    source = read_dicom_frame(name, data, 0)          # only files B supports are exported
    original = dcmread(BytesIO(data))
    burned = str(original.get("BurnedInAnnotation", "") or "").strip().upper()
    if burned == "YES":
        raise DicomUnsupportedError("BurnedInAnnotation이 YES입니다. 픽셀에 새겨진 정보는 태그 비식별로 지울 수 없어 "
                                    "반출하지 않습니다.")

    out = Dataset()
    kept = []
    for keyword in KEEP:
        if keyword in original:
            setattr(out, keyword, original[keyword].value)
            kept.append(keyword)
    replaced = []
    for keyword in REPLACED_UIDS:
        if keyword in original:
            setattr(out, keyword, derived_uid(str(original[keyword].value), salt))
            replaced.append(keyword)
    out.PatientID = pseudonym
    out.PatientName = pseudonym
    out.IssuerOfPatientID = issuer
    out.PatientIdentityRemoved = "YES"
    out.DeidentificationMethod = ANONYMIZE_METHOD
    out.PixelData = original.PixelData                  # same encoded bytes, same transfer syntax
    out["PixelData"].VR = original["PixelData"].VR

    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = out.SOPClassUID
    meta.MediaStorageSOPInstanceUID = out.SOPInstanceUID
    meta.TransferSyntaxUID = original.file_meta.TransferSyntaxUID
    meta.ImplementationClassUID = PYDICOM_IMPLEMENTATION_UID
    out.file_meta = meta
    stream = BytesIO()
    dcmwrite(stream, out, enforce_file_format=True)
    exported = stream.getvalue()

    _verify_export(exported, source, original)
    report = {
        "method": ANONYMIZE_METHOD,
        "source_id": source.source_id,
        "output_id": sha256(exported).hexdigest(),
        "kept": kept,
        "replaced": replaced + ["PatientID", "PatientName", "IssuerOfPatientID"],
        "added": ["PatientIdentityRemoved", "DeidentificationMethod"],
        "removed_count": sum(1 for element in original if element.keyword not in kept
                             and element.keyword not in REPLACED_UIDS and element.keyword != "PixelData"),
        "burned_in_annotation": burned or "not_recorded",
        "requires_visual_review": burned != "NO",
        "pixel_data_unchanged": True,
    }
    return AnonymizedDicom(exported, report)


def _verify_export(exported: bytes, source: DicomImport, original) -> None:
    """The output must be readable by B, keep the same pixels and carry no identifying attribute."""
    check = dcmread(BytesIO(exported))
    leaked = [keyword for keyword in IDENTIFYING if keyword in check and keyword != "PatientName"]
    if leaked or any(element.tag.is_private for element in check) or \
            any(element.VR == "SQ" for element in check) or check.get("PatientName") != check.get("PatientID"):
        raise DicomInvalidValueError("비식별 결과에 식별 가능한 태그가 남았습니다.")
    if check.PixelData != original.PixelData:
        raise DicomInvalidValueError("비식별 결과의 픽셀 데이터가 원본과 다릅니다.")
    again = read_dicom_frame("export.dcm", exported, 0)
    if again.display_image.tobytes() != source.display_image.tobytes():
        raise DicomInvalidValueError("비식별 결과를 다시 읽은 표시 영상이 원본과 다릅니다.")


def anonymized_png(imported: DicomImport) -> bytes:
    """The display image as PNG with no text, time or EXIF chunks (pixels only)."""
    if not isinstance(imported, DicomImport):
        raise TypeError("dicom_input.read_dicom 또는 read_dicom_frame의 결과가 필요합니다.")
    image = Image.frombytes("RGB", imported.display_image.size, imported.display_image.tobytes())
    stream = BytesIO()
    image.save(stream, "PNG", optimize=False)
    return stream.getvalue()


def png_chunk_types(png: bytes) -> list[str]:
    """Chunk types of a PNG file, for checking that no metadata chunk was written."""
    if png[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("PNG가 아닙니다.")
    types, position = [], 8
    while position + 8 <= len(png):
        length = int.from_bytes(png[position:position + 4], "big")
        types.append(png[position + 4:position + 8].decode("ascii"))
        position += 12 + length
    return types
