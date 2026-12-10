"""Root compatibility shim for `dental_finding_store`; canonical module is `plugins.finding_store`."""

import sys

from plugins import finding_store as _impl

sys.modules[__name__] = _impl
