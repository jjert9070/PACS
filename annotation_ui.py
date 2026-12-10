"""Root compatibility shim for legacy Streamlit module `annotation_ui`."""

import sys

from src.pacs.legacy_streamlit import annotation_ui as _impl

sys.modules[__name__] = _impl
