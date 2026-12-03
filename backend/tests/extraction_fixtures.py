"""Version-aware test seeds; no app imports until the fixture is used."""

def current_extraction_prefix():
    from core.doc_freshness_service import EXTRACTION_VERSION

    return f"ev{EXTRACTION_VERSION}:"
