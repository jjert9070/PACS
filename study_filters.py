"""Root compatibility shim for `study_filters`; canonical module is `src.pacs.domains.study.study_filters`."""

import sys

from src.pacs.domains.study import study_filters as _impl

sys.modules[__name__] = _impl
