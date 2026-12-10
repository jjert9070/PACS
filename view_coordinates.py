"""Root compatibility shim for `view_coordinates`; canonical module is `src.pacs.shared.view_coordinates`."""

import sys

from src.pacs.shared import view_coordinates as _impl

sys.modules[__name__] = _impl
