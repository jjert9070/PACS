"""Root compatibility shim for legacy Streamlit module `case_processing`."""

import sys

from src.pacs.legacy_streamlit import case_processing as _impl

sys.modules[__name__] = _impl
