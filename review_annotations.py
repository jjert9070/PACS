"""Root compatibility shim for `review_annotations`; canonical module is `src.pacs.domains.review.review_annotations`."""

import sys

from src.pacs.domains.review import review_annotations as _impl

sys.modules[__name__] = _impl
