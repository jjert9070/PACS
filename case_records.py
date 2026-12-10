"""Root compatibility shim for `case_records`; canonical module is `src.pacs.domains.study.case_records`."""

import sys

from src.pacs.domains.study import case_records as _impl

sys.modules[__name__] = _impl
