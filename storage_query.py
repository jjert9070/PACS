"""Root compatibility shim for `storage_query`; canonical module is `src.pacs.infra.storage_query`."""

import sys

from src.pacs.infra import storage_query as _impl

sys.modules[__name__] = _impl
