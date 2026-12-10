"""Root compatibility shim for `dicomweb_client`; canonical module is `src.pacs.infra.dicomweb_client`."""

import sys

from src.pacs.infra import dicomweb_client as _impl

sys.modules[__name__] = _impl
