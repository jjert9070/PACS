"""Root compatibility shim for `case_client`; canonical module is `src.pacs.infra.case_client`."""

import sys

from src.pacs.infra import case_client as _impl

sys.modules[__name__] = _impl
