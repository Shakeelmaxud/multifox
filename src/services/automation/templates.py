"""RPA template definitions, strict validation and on-disk storage.

A template is a plain JSON document::

    {
      "name": "open-site-and-scroll",
      "description": "Open a site and scroll down twice.",
      "steps": [
        {"type": "navigate", "url": "https://example.com"},
        {"type": "wait", "seconds": 2},
        {"type": "scroll", "pixels": 800}
      ]
    }

Validation is deliberately strict: the template must contain exactly the
fields ``name``, ``description`` and ``steps``; every step must be an object
with a known ``type`` and exactly the fields that type allows; every value
must have the right type and be in range; URLs must pass the same allow-list
as page control (``http``/``https``/``about:blank`` only, see
:func:`src.services.browser.control._check_url`). Anything else raises
:class:`TemplateValidationError` and nothing is stored or run.
"""

from __future__ import annotations

import json
import logging
import pathlib
import re
from typing import Any

from ...core.config import DATA_DIR
from ..browser.control import ControlError, _check_url

logger = logging.getLogger("automation.templates")

# ---------------------------------------------------------------------------
# Step definitions
# ---------------------------------------------------------------------------
# Each step type maps to the fields it allows. A field entry is
# (required, validator, default). The validator raises ValueError on a bad
# value and returns the normalised value otherwise.

_WAIT_UNTIL = ("load", "domcontentloaded", "networkidle", "commit")
_MAX_STEPS = 100
_MAX_TEXT = 20_000
_MAX_SCRIPT = 200_000


def _non_empty_str(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("must be a non-empty string")
    return value


def _str(value: Any, *, max_length: int | None = None) -> str:
    if not isinstance(value, str):
        raise ValueError("must be a string")
    if max_length is not None and len(value) > max_length:
        raise ValueError(f"must be at most {max_length} characters")
    return value


def _bool(value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError("must be a boolean")
    return value


def _int(value: Any, *, minimum: int, maximum: int) -> int:
    # bool is a subclass of int: reject it explicitly.
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("must be an integer")
    if not minimum <= value <= maximum:
        raise ValueError(f"must be between {minimum} and {maximum}")
    return value


def _number(value: Any, *, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("must be a number")
    if not minimum <= value <= maximum:
        raise ValueError(f"must be between {minimum} and {maximum}")
    return float(value)


def _timeout_ms(value: Any) -> int:
    return _int(value, minimum=100, maximum=120_000)


def _url(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("must be a non-empty URL string")
    try:
        return _check_url(value)
    except ControlError as e:
        raise ValueError(str(e)) from e


def _wait_until(value: Any) -> str:
    if value not in _WAIT_UNTIL:
        raise ValueError(f"must be one of {', '.join(_WAIT_UNTIL)}")
    return value


def _selector(value: Any) -> str:
    return _non_empty_str(value)


# step type -> {field: (required, validator, default)}
STEP_FIELDS: dict[str, dict[str, tuple[bool, Any, Any]]] = {
    "navigate": {
        "url": (True, _url, None),
        "wait_until": (False, _wait_until, "load"),
    },
    "wait": {
        "seconds": (True, lambda v: _number(v, minimum=0.1, maximum=300), None),
    },
    "wait_for": {
        "selector": (True, _selector, None),
        "timeout": (False, _timeout_ms, 15_000),
    },
    "click": {
        "selector": (True, _selector, None),
        "timeout": (False, _timeout_ms, 10_000),
    },
    "type": {
        "selector": (True, _selector, None),
        "text": (True, lambda v: _str(v, max_length=_MAX_TEXT), None),
        "submit": (False, _bool, False),
        "clear": (False, _bool, True),
        "timeout": (False, _timeout_ms, 10_000),
    },
    "press": {
        "key": (True, _non_empty_str, None),
        "selector": (False, lambda v: None if v is None else _selector(v), None),
    },
    "scroll": {
        "pixels": (True, lambda v: _int(v, minimum=-100_000, maximum=100_000), None),
    },
    "screenshot": {
        "full_page": (False, _bool, False),
    },
    "evaluate": {
        "script": (
            True,
            lambda v: _str(_non_empty_str(v), max_length=_MAX_SCRIPT),
            None,
        ),
    },
}

STEP_TYPES = tuple(STEP_FIELDS)

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.\-]{0,63}$")
_TEMPLATE_FIELDS = {"name", "description", "steps"}


class TemplateValidationError(ValueError):
    """A template document or a step in it failed strict validation."""


def validate_step(step: Any, index: int) -> dict[str, Any]:
    """Validate one step and return its normalised form (defaults filled in)."""
    where = f"steps[{index}]"
    if not isinstance(step, dict):
        raise TemplateValidationError(f"{where}: step must be an object")
    step_type = step.get("type")
    if not isinstance(step_type, str) or step_type not in STEP_FIELDS:
        raise TemplateValidationError(
            f"{where}: unknown step type {step_type!r}; allowed types: {', '.join(STEP_TYPES)}"
        )
    allowed = STEP_FIELDS[step_type]
    unknown = sorted(set(step) - set(allowed) - {"type"})
    if unknown:
        raise TemplateValidationError(
            f"{where}: unknown field(s) for step type '{step_type}': {', '.join(unknown)}"
        )
    normalised: dict[str, Any] = {"type": step_type}
    for field, (required, validator, default) in allowed.items():
        if field in step:
            try:
                normalised[field] = validator(step[field])
            except ValueError as e:
                raise TemplateValidationError(f"{where}.{field}: {e}") from e
        elif required:
            raise TemplateValidationError(
                f"{where}: missing required field '{field}' for step type '{step_type}'"
            )
        else:
            normalised[field] = default
    return normalised


def validate_template_name(name: Any) -> str:
    """A template name doubles as a file name: no separators, no escapes."""
    if not isinstance(name, str) or not _NAME_RE.match(name):
        raise TemplateValidationError(
            "name must be 1-64 characters, start with a letter or digit and "
            "contain only letters, digits, spaces, '.', '_' or '-'"
        )
    return name


def validate_template(data: Any) -> dict[str, Any]:
    """Validate a whole template document; return its normalised form."""
    if not isinstance(data, dict):
        raise TemplateValidationError("template must be a JSON object")
    unknown = sorted(set(data) - _TEMPLATE_FIELDS)
    if unknown:
        raise TemplateValidationError(f"unknown top-level field(s): {', '.join(unknown)}")
    if "name" not in data:
        raise TemplateValidationError("missing required field 'name'")
    if "steps" not in data:
        raise TemplateValidationError("missing required field 'steps'")
    name = validate_template_name(data["name"])
    description = data.get("description", "")
    if not isinstance(description, str) or len(description) > 500:
        raise TemplateValidationError("description must be a string of at most 500 characters")
    steps = data["steps"]
    if not isinstance(steps, list) or not steps:
        raise TemplateValidationError("steps must be a non-empty list")
    if len(steps) > _MAX_STEPS:
        raise TemplateValidationError(f"steps must contain at most {_MAX_STEPS} steps")
    return {
        "name": name,
        "description": description,
        "steps": [validate_step(step, i) for i, step in enumerate(steps)],
    }


# ---------------------------------------------------------------------------
# Built-in templates (shipped with the code)
# ---------------------------------------------------------------------------

BUILTIN_DIR = pathlib.Path(__file__).resolve().parent / "builtin"


def _load_builtin_file(path: pathlib.Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        template = validate_template(data)
    except (OSError, json.JSONDecodeError, TemplateValidationError) as e:
        logger.warning("Skipping invalid built-in template %s: %s", path.name, e)
        return None
    if template["name"] != path.stem:
        logger.warning(
            "Skipping built-in template %s: its name %r does not match its file name",
            path.name,
            template["name"],
        )
        return None
    return template


def list_builtin_templates(builtin_dir: pathlib.Path | None = None) -> list[dict[str, Any]]:
    """All valid built-in templates, each with ``builtin: True``."""
    directory = builtin_dir or BUILTIN_DIR
    templates = []
    if not directory.is_dir():
        return templates
    for path in sorted(directory.glob("*.json")):
        template = _load_builtin_file(path)
        if template is not None:
            templates.append({**template, "builtin": True})
    return templates


# Validated at import time so a broken shipped template fails loudly in tests.
BUILTIN_TEMPLATES: list[dict[str, Any]] = list_builtin_templates()


def get_builtin_template(name: str) -> dict[str, Any] | None:
    for template in BUILTIN_TEMPLATES:
        if template["name"] == name:
            return template
    return None


# ---------------------------------------------------------------------------
# On-disk store (user templates under DATA_DIR/rpa_templates/)
# ---------------------------------------------------------------------------


class TemplateStore:
    """User templates: one JSON file per template under ``templates_dir``.

    A user template may not shadow a built-in name: built-ins are read-only
    and are never overwritten or deleted through this store.
    """

    def __init__(
        self,
        templates_dir: str | pathlib.Path | None = None,
    ) -> None:
        self.templates_dir = pathlib.Path(templates_dir or pathlib.Path(DATA_DIR) / "rpa_templates")

    # -- paths ---------------------------------------------------------------

    def _path(self, name: str) -> pathlib.Path:
        return self.templates_dir / f"{validate_template_name(name)}.json"

    # -- reads ---------------------------------------------------------------

    def list_templates(self) -> list[dict[str, Any]]:
        """Summaries of every template: built-ins first, then user templates."""
        seen = {t["name"] for t in BUILTIN_TEMPLATES}
        summaries = [
            {
                "name": t["name"],
                "description": t["description"],
                "steps": len(t["steps"]),
                "builtin": True,
            }
            for t in BUILTIN_TEMPLATES
        ]
        if self.templates_dir.is_dir():
            for path in sorted(self.templates_dir.glob("*.json")):
                try:
                    template = validate_template(json.loads(path.read_text(encoding="utf-8")))
                except (OSError, json.JSONDecodeError, TemplateValidationError) as e:
                    logger.warning("Skipping invalid user template %s: %s", path.name, e)
                    continue
                if template["name"] in seen:
                    continue
                seen.add(template["name"])
                summaries.append(
                    {
                        "name": template["name"],
                        "description": template["description"],
                        "steps": len(template["steps"]),
                        "builtin": False,
                    }
                )
        return summaries

    def get_template(self, name: str) -> dict[str, Any] | None:
        """Full template (user file wins over a same-named built-in)."""
        validate_template_name(name)
        path = self._path(name)
        if path.is_file():
            try:
                template = validate_template(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError, TemplateValidationError) as e:
                raise TemplateValidationError(f"stored template '{name}' is invalid: {e}") from e
            return {**template, "builtin": False}
        builtin = get_builtin_template(name)
        if builtin is not None:
            return dict(builtin)
        return None

    # -- writes --------------------------------------------------------------

    def save_template(self, data: Any) -> dict[str, Any]:
        """Validate and store a user template; returns the normalised template.

        Raises TemplateValidationError for bad data and for names that would
        shadow a built-in template.
        """
        template = validate_template(data)
        if get_builtin_template(template["name"]) is not None:
            raise TemplateValidationError(
                f"template name '{template['name']}' is a built-in template and cannot be changed"
            )
        self.templates_dir.mkdir(parents=True, exist_ok=True)
        self._path(template["name"]).write_text(
            json.dumps(template, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return {**template, "builtin": False}

    def delete_template(self, name: str) -> bool:
        """Delete a user template. Returns False when there is none.

        Raises TemplateValidationError when the name is a built-in template.
        """
        validate_template_name(name)
        if get_builtin_template(name) is not None:
            raise TemplateValidationError(f"built-in template '{name}' cannot be deleted")
        path = self._path(name)
        if not path.is_file():
            return False
        path.unlink()
        return True
