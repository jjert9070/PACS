"""Root compatibility shim for `dicom_instance_store`; canonical module is `src.pacs.domains.dicom.dicom_instance_store`."""

import sys

from src.pacs.domains.dicom import dicom_instance_store as _impl

sys.modules[__name__] = _impl
