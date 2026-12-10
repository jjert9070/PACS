"""Root compatibility shim for `local_storage`; canonical module is `src.pacs.infra.local_storage`."""

import sys

from src.pacs.infra import local_storage as _impl

sys.modules[__name__] = _impl
