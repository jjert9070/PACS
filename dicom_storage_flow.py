"""Root compatibility shim for `dicom_storage_flow`; canonical module is `src.pacs.domains.dicom.dicom_storage_flow`."""

import sys

from src.pacs.domains.dicom import dicom_storage_flow as _impl

sys.modules[__name__] = _impl
