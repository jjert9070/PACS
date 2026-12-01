"""Root compatibility shim for `anonymize_export`; canonical module is `src.pacs.domains.dicom.anonymize_export`."""

import sys

from src.pacs.domains.dicom import anonymize_export as _impl

sys.modules[__name__] = _impl
