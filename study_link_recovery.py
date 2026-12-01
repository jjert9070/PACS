"""Root compatibility shim for `study_link_recovery`; canonical module is `src.pacs.domains.study.study_link_recovery`."""

import sys

from src.pacs.domains.study import study_link_recovery as _impl

sys.modules[__name__] = _impl
