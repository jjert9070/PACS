"""Root compatibility shim for `patient_study_store`; canonical module is `src.pacs.domains.study.patient_study_store`."""

import sys

from src.pacs.domains.study import patient_study_store as _impl

sys.modules[__name__] = _impl
