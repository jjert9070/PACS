"""Root compatibility shim for legacy Streamlit module `roi_ui`."""

import sys

from src.pacs.legacy_streamlit import roi_ui as _impl

sys.modules[__name__] = _impl
