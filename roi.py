"""Root compatibility shim for `roi`; canonical module is `src.pacs.domains.imaging.roi`."""

import sys

from src.pacs.domains.imaging import roi as _impl

sys.modules[__name__] = _impl
