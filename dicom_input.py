"""Root compatibility shim for `dicom_input`; canonical module is `src.pacs.domains.dicom.dicom_input`."""

import sys

from src.pacs.domains.dicom import dicom_input as _impl

sys.modules[__name__] = _impl
