"""Root compatibility shim for `mpr_volume`; canonical module is `src.pacs.domains.imaging.mpr_volume`."""

import sys

from src.pacs.domains.imaging import mpr_volume as _impl

sys.modules[__name__] = _impl
