"""Root compatibility shim for `review_retry`; canonical module is `src.pacs.domains.review.review_retry`."""

import sys

from src.pacs.domains.review import review_retry as _impl

sys.modules[__name__] = _impl
