"""Root compatibility shim for `review_pending`; canonical module is `src.pacs.domains.review.review_pending`."""

import sys

from src.pacs.domains.review import review_pending as _impl

sys.modules[__name__] = _impl
