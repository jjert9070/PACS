"""Root compatibility shim for `comparison_state`; canonical module is `src.pacs.domains.study.comparison_state`."""

import sys

from src.pacs.domains.study import comparison_state as _impl

sys.modules[__name__] = _impl
