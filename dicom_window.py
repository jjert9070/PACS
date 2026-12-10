"""Root compatibility shim for `dicom_window`; canonical module is `src.pacs.domains.dicom.dicom_window`."""

import sys

from src.pacs.domains.dicom import dicom_window as _impl

sys.modules[__name__] = _impl
