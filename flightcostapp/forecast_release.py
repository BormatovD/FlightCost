"""Public forecast edition shipped by this application revision."""
from pathlib import Path

BASE = "fdbb33d8682c1ea399b96ac1309e9d5e64f015a186aeb4c387265c721e3db270"
EDITION = "4cb093c69c2c2d2b8389512d774793ab203ded3c4a3c92a3116f20c01afe9c15"
ARCHIVE_SHA256 = "5712d2fc58413bb67d367e98720162b9710c6eb42be61882c2cfca733dbd69c8"
RELEASES = Path("/srv/fca/site/forecast-releases")


def published_outputs(configured: Path) -> Path:
    # Managed installations select their edition with the Git revision.
    # An explicit local review path still points at the reviewer's own files.
    if configured == RELEASES / BASE:
        return RELEASES / EDITION
    return configured
