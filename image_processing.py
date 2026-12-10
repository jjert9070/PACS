"""Root compatibility shim for `image_processing`; canonical module is `src.pacs.domains.imaging.image_processing`."""

import sys

from src.pacs.domains.imaging import image_processing as _impl

sys.modules[__name__] = _impl
