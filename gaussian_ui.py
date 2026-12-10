"""Root compatibility shim for legacy Streamlit module `gaussian_ui`."""

import sys

from src.pacs.legacy_streamlit import gaussian_ui as _impl

sys.modules[__name__] = _impl
