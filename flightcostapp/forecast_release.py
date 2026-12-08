"""Public forecast edition shipped by this application revision."""
from pathlib import Path

BASE = "fdbb33d8682c1ea399b96ac1309e9d5e64f015a186aeb4c387265c721e3db270"
EDITION = "5559f0a3a495ca5088b05036c3d3887c443b1905c0be9ffa9ee3dc5381523750"
ARCHIVE_SHA256 = "917d2517ea36d6698b2e17e6197c4fd448fb02918f944aa5ba67799ccf8a763d"
RELEASES = Path("/srv/fca/site/forecast-releases")


def published_outputs(configured: Path) -> Path:
    # Managed installations select their edition with the Git revision.
    # An explicit local review path still points at the reviewer's own files.
    if configured == RELEASES / BASE:
        return RELEASES / EDITION
    return configured
