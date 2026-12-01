"""Root compatibility shim for legacy Streamlit module `patient_study_ui`."""

import sys

from src.pacs.legacy_streamlit import patient_study_ui as _impl

sys.modules[__name__] = _impl
