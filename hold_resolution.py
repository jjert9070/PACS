"""Root compatibility shim for `hold_resolution`; canonical module is `src.pacs.domains.report.hold_resolution`."""

import sys

from src.pacs.domains.report import hold_resolution as _impl

sys.modules[__name__] = _impl
