"""Root compatibility shim for `dicom_original_storage`; canonical module is `src.pacs.infra.dicom_original_storage`."""

import sys

from src.pacs.infra import dicom_original_storage as _impl

sys.modules[__name__] = _impl
