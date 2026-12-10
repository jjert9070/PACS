"""Root compatibility shim for `measurement_tools`; canonical module is `src.pacs.domains.imaging.measurement_tools`."""

import sys

from src.pacs.domains.imaging import measurement_tools as _impl

sys.modules[__name__] = _impl
