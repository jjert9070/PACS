"""Root compatibility shim for `patient_study_api`; canonical module is `src.pacs.domains.study.patient_study_api`."""

import sys

from src.pacs.domains.study import patient_study_api as _impl

sys.modules[__name__] = _impl
