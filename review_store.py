"""Root compatibility shim for `review_store`; canonical module is `src.pacs.domains.review.review_store`."""

import sys

from src.pacs.domains.review import review_store as _impl

sys.modules[__name__] = _impl
