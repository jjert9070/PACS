"""Root compatibility shim for `vtk_handoff`; canonical module is `src.pacs.domains.imaging.vtk_handoff`."""

import sys

from src.pacs.domains.imaging import vtk_handoff as _impl

sys.modules[__name__] = _impl
