"""Root compatibility shim for `viewer_overlay_store`; canonical module is `src.pacs.domains.overlay.viewer_overlay_store`."""

import sys

from src.pacs.domains.overlay import viewer_overlay_store as _impl

sys.modules[__name__] = _impl
