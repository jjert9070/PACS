"""Root compatibility shim for `report_store`; canonical module is `src.pacs.domains.report.report_store`."""

import sys

from src.pacs.domains.report import report_store as _impl

sys.modules[__name__] = _impl
