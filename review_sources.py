"""Root compatibility shim for `review_sources`; canonical module is `src.pacs.domains.review.review_sources`."""

import sys

from src.pacs.domains.review import review_sources as _impl

sys.modules[__name__] = _impl
