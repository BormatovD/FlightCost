"""Public forecast edition shipped by this application revision."""
from pathlib import Path

BASE = "fdbb33d8682c1ea399b96ac1309e9d5e64f015a186aeb4c387265c721e3db270"
EDITION = "574d6aa85bed29b65de48f594b831e9f42185fba0b2360619acf70338592c08b"
ARCHIVE_SHA256 = "a86fca4122f246110c7f0df0304c4e9c28d6bc1908cc19f9e1708a3d844085ab"
RELEASES = Path("/srv/fca/site/forecast-releases")


def published_outputs(configured: Path) -> Path:
    # Managed installations select their edition with the Git revision.
    # An explicit local review path still points at the reviewer's own files.
    if configured == RELEASES / BASE:
        return RELEASES / EDITION
    return configured
