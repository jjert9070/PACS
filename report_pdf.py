"""Root compatibility shim for `report_pdf`; canonical module is `src.pacs.infra.report_pdf`."""

import sys

from src.pacs.infra import report_pdf as _impl

sys.modules[__name__] = _impl
