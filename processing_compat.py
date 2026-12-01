"""Root compatibility shim for `processing_compat`; canonical module is `src.pacs.domains.imaging.processing_compat`."""

import sys

from src.pacs.domains.imaging import processing_compat as _impl

sys.modules[__name__] = _impl
