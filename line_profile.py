"""Root compatibility shim for `line_profile`; canonical module is `src.pacs.domains.imaging.line_profile`."""

import sys

from src.pacs.domains.imaging import line_profile as _impl

sys.modules[__name__] = _impl
