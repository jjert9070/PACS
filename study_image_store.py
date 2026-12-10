"""Root compatibility shim for `study_image_store`; canonical module is `src.pacs.domains.study.study_image_store`."""

import sys

from src.pacs.domains.study import study_image_store as _impl

sys.modules[__name__] = _impl
