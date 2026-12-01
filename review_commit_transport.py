"""Root compatibility shim for `review_commit_transport`; canonical module is `src.pacs.domains.review.review_commit_transport`."""

import sys

from src.pacs.domains.review import review_commit_transport as _impl

sys.modules[__name__] = _impl
