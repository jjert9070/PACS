"""Root compatibility entry point for `streamlit run app.py` and AppTest."""

import sys

from src.pacs.legacy_streamlit import app as _impl

if __name__ == "__main__":
    _impl.main()
else:
    sys.modules[__name__] = _impl
