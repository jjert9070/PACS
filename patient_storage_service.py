"""Root compatibility shim for `patient_storage_service`; canonical module is `src.pacs.domains.study.patient_storage_service`."""

import sys

from src.pacs.domains.study import patient_storage_service as _impl

sys.modules[__name__] = _impl
