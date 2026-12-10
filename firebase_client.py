"""Root compatibility shim for `firebase_client`; canonical module is `src.pacs.infra.firebase_client`."""

import sys

from src.pacs.infra import firebase_client as _impl

sys.modules[__name__] = _impl
