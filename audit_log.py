"""Root compatibility shim for `audit_log`; canonical module is `src.pacs.domains.audit.audit_log`."""

import sys

from src.pacs.domains.audit import audit_log as _impl

sys.modules[__name__] = _impl
