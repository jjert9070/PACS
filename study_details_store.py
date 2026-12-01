"""Root compatibility shim for `study_details_store`; canonical module is `src.pacs.domains.study.study_details_store`."""

import sys

from src.pacs.domains.study import study_details_store as _impl

sys.modules[__name__] = _impl
