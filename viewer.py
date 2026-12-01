"""Root compatibility shim for legacy Streamlit module `viewer`."""

import sys

from src.pacs.legacy_streamlit import viewer as _impl

sys.modules[__name__] = _impl
