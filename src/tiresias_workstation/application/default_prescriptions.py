"""Assemble the default prescription rules, mapping, and local catalogs."""

import logging
from pathlib import Path

from tiresias_workstation.adapters.library_store import LibraryStore
from tiresias_workstation.application.fitting_library import FittingLibrary, LibraryPrescriptionCatalog

from tiresias_workstation.adapters.bundled_prescriptions import (
    BUNDLED_PRESCRIPTION_CATALOG,
)
from tiresias_workstation.adapters.json_prescription_store import (
    JsonPrescriptionStore,
)
from tiresias_workstation.adapters.prescription_catalogs import (
    CompositePrescriptionCatalog,
)
from tiresias_workstation.adapters.pyclarity_camfit import PyClarityCamfitRule
from tiresias_workstation.adapters.sigma_dsp_mapper import SigmaDspMapper
from tiresias_workstation.application.prescription_workbench import (
    PrescriptionWorkbench,
)
from tiresias_workstation.domain.prescriptions import PrescriptionCatalog

_LOG = logging.getLogger(__name__)


def create_default_prescription_services(
    directory: Path,
) -> tuple[PrescriptionWorkbench, PrescriptionCatalog]:
    """Create application services sharing one local JSON store.

    Args:
        directory: Application-owned directory for generated artifacts.

    Returns:
        Workbench for fitting operations and combined bundled/local catalog.
    """
    store = JsonPrescriptionStore(directory)
    library = FittingLibrary(LibraryStore(directory / "library"), (PyClarityCamfitRule(),))
    for artifact in store.list():
        try:
            library.import_legacy(artifact)
        # Startup must not depend on one old file; a failed import is retried
        # at the next start because it is only marked done after it completes.
        except Exception:
            _LOG.warning("Could not import legacy prescription %s", artifact.artifact_id, exc_info=True)
    workbench = PrescriptionWorkbench(
        (PyClarityCamfitRule(),),
        SigmaDspMapper(),
        store,
        library=library,
    )
    catalog = CompositePrescriptionCatalog(
        BUNDLED_PRESCRIPTION_CATALOG,
        LibraryPrescriptionCatalog(library),
    )
    return workbench, catalog
