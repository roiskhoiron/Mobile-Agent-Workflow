"""Every code term in docs/glossary.md must exist in src/agent, so the ubiquitous language does not drift."""

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def test_glossary_terms_exist_in_code() -> None:
    glossary = (REPO / "docs" / "glossary.md").read_text(encoding="utf-8")
    code = "\n".join(p.read_text(encoding="utf-8") for p in (REPO / "src" / "agent").rglob("*.py"))
    terms = []
    for line in glossary.splitlines():
        if line.startswith("| `"):
            first_cell = line.split("|")[1]
            terms += re.findall(r"`([A-Za-z][A-Za-z-]*)`", first_cell)
    assert len(terms) >= 20
    missing = [
        t for t in terms if t != "dry-run" and not re.search(rf"\b(class|def)\s+{t}(Port)?\b|\b{t}(Port)?\(", code)
    ]
    assert not missing, f"glossary terms with no class/function in src/agent: {missing}"
    assert "dry_run" in code
