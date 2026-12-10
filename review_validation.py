"""Root compatibility shim for `review_validation`; canonical module is `src.pacs.domains.review.review_validation`."""

import sys

from src.pacs.domains.review import review_validation as _impl

sys.modules[__name__] = _impl
