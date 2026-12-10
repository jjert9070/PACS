"""Root compatibility shim for `dicom_registration`; canonical module is `src.pacs.domains.dicom.dicom_registration`."""

import sys

from src.pacs.domains.dicom import dicom_registration as _impl

sys.modules[__name__] = _impl
