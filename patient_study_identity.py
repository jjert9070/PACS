"""Root compatibility shim for `patient_study_identity`; canonical module is `src.pacs.shared.patient_study_identity`."""

import sys

from src.pacs.shared import patient_study_identity as _impl

sys.modules[__name__] = _impl
