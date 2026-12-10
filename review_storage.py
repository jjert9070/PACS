"""Root compatibility shim for `review_storage`; canonical module is `src.pacs.domains.review.review_storage`."""

import sys

from src.pacs.domains.review import review_storage as _impl

sys.modules[__name__] = _impl
