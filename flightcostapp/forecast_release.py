"""Public forecast edition shipped by this application revision."""
from pathlib import Path

BASE = "fdbb33d8682c1ea399b96ac1309e9d5e64f015a186aeb4c387265c721e3db270"
EDITION = "34de50d562c4562c629c661af9b34d8c6dc8cefbedb415fae80cb2cb2a425f8f"
ARCHIVE_SHA256 = "bdc0f804df640da0e6f72d81ce3b4af0b8d1e7afb52256c7abefb67d84f90f76"
RELEASES = Path("/srv/fca/site/forecast-releases")


def published_outputs(configured: Path) -> Path:
    # Managed installations select their edition with the Git revision.
    # An explicit local review path still points at the reviewer's own files.
    if configured == RELEASES / BASE:
        return RELEASES / EDITION
    return configured
