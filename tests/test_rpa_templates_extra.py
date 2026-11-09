"""Extra RPA template tests: every shipped built-in template must validate.

Loads ALL built-in templates (the original 4 plus every new one) through
the real loader/validator and asserts each validates, names are unique and
match their file names, step counts are within limits, and no template
carries a real credential, email address or password value. Placeholders
such as YOUR_EMAIL_HERE are allowed and expected in form-fill templates.
No real browser, no network.
"""

import json
import re

from src.services.automation.templates import (
    BUILTIN_DIR,
    BUILTIN_TEMPLATES,
    list_builtin_templates,
    validate_template,
)

EXPECTED_ORIGINALS = {
    "open-site-and-scroll",
    "search-duckduckgo",
    "open-site-and-screenshot",
    "open-site-full-page-screenshot",
}

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _raw_documents():
    """The raw JSON documents on disk, keyed by file stem."""
    documents = {}
    for path in sorted(BUILTIN_DIR.glob("*.json")):
        documents[path.stem] = json.loads(path.read_text(encoding="utf-8"))
    return documents


def test_all_builtin_templates_validate():
    templates = list_builtin_templates()
    # 4 originals + at least 16 new ones.
    assert len(templates) >= 20
    assert {t["name"] for t in templates} >= EXPECTED_ORIGINALS
    for template in templates:
        assert template["builtin"] is True
        # Re-validating the already-normalised form must be a no-op
        # (minus the "builtin" metadata key, which is not part of the doc).
        document = {k: v for k, v in template.items() if k != "builtin"}
        assert validate_template(document) == document


def test_builtin_names_unique_and_match_filenames():
    raw = _raw_documents()
    names = [doc["name"] for doc in raw.values()]
    assert len(names) == len(set(names))  # unique
    for stem, doc in raw.items():
        assert doc["name"] == stem
    # The loader must not silently skip any file on disk (e.g. an invalid
    # template is dropped with only a warning, so compare the two sets).
    loaded = {t["name"] for t in list_builtin_templates()}
    assert loaded == set(names)
    assert len(BUILTIN_TEMPLATES) == len(names)


def test_builtin_step_counts_and_descriptions_within_limits():
    for template in list_builtin_templates():
        assert 1 <= len(template["steps"]) <= 100
        assert isinstance(template["description"], str)
        assert 0 < len(template["description"]) <= 500


def test_builtin_navigate_steps_use_https():
    for template in list_builtin_templates():
        for step in template["steps"]:
            if step["type"] == "navigate":
                assert step["url"].startswith("https://"), template["name"]


def test_no_template_contains_real_credentials():
    for template in list_builtin_templates():
        for step in template["steps"]:
            if step["type"] == "type":
                text = step["text"]
                # No real email address or password value in typed text;
                # obvious placeholders such as YOUR_EMAIL_HERE are allowed.
                assert "@" not in text, f"{template['name']}: '@' in typed text"
                assert "password" not in text.lower(), template["name"]
                assert not EMAIL_RE.search(text), template["name"]
            if step["type"] == "navigate":
                # No userinfo (user:pass@host) smuggled into a URL.
                host = step["url"].split("://", 1)[-1].split("/", 1)[0]
                assert "@" not in host, template["name"]
        blob = json.dumps(template)
        assert "password" not in blob.lower(), template["name"]
        assert not EMAIL_RE.search(blob), template["name"]
