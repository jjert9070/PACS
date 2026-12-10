"""Root compatibility shim for legacy Streamlit module `case_records_ui`."""

import sys

from src.pacs.legacy_streamlit import case_records_ui as _impl

sys.modules[__name__] = _impl
