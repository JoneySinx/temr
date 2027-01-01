from pathlib import Path

TEMPLATES = Path(__file__).with_name("templates")


def read_template(name: str) -> str:
    """Load a bundled template without altering whitespace or asset hashes."""
    return (TEMPLATES / name).read_text(encoding="utf-8")
