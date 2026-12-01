"""Root compatibility shim for `series_store`; canonical module is `src.pacs.domains.dicom.series_store`."""

import sys

from src.pacs.domains.dicom import series_store as _impl

sys.modules[__name__] = _impl
