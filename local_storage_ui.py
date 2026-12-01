"""Root compatibility shim for legacy Streamlit module `local_storage_ui`."""

import sys

from src.pacs.legacy_streamlit import local_storage_ui as _impl

sys.modules[__name__] = _impl
