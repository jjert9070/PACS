"""Root compatibility shim for legacy Streamlit module `review_ui`."""

import sys

from src.pacs.legacy_streamlit import review_ui as _impl

sys.modules[__name__] = _impl
