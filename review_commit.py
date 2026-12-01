"""Root compatibility shim for `review_commit`; canonical module is `src.pacs.domains.review.review_commit`."""

import sys

from src.pacs.domains.review import review_commit as _impl

sys.modules[__name__] = _impl
