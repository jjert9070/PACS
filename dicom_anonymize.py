"""Root compatibility shim for `dicom_anonymize`; canonical module is `src.pacs.domains.dicom.dicom_anonymize`."""

import sys

from src.pacs.domains.dicom import dicom_anonymize as _impl

sys.modules[__name__] = _impl
