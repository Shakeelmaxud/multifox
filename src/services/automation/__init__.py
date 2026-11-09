"""RPA (no-code automation) templates for MultiFox.

A template is a JSON document: a name, an optional description and an
ordered list of steps. Steps run, in order, against a *running* profile
through the existing page-control actions only
(:mod:`src.services.browser.control` via ``BrowserLauncher.control``) —
this package never talks to a browser directly.

Templates live in two places:

* built-in templates shipped with the code, as JSON files under
  :mod:`src.services.automation.builtin`;
* user templates, one JSON file per template under
  ``DATA_DIR/rpa_templates/`` (the file name is the template name).

Validation is strict: an unknown step type, an unknown field, a bad
parameter or a disallowed URL is rejected before anything is stored or run.
"""

from __future__ import annotations

from .runner import RunLog, RunnerError, TemplateRunner, get_run, list_runs
from .templates import (
    BUILTIN_TEMPLATES,
    STEP_TYPES,
    TemplateStore,
    TemplateValidationError,
    get_builtin_template,
    list_builtin_templates,
    validate_template,
)

__all__ = [
    "BUILTIN_TEMPLATES",
    "STEP_TYPES",
    "RunnerError",
    "RunLog",
    "TemplateRunner",
    "TemplateStore",
    "TemplateValidationError",
    "get_builtin_template",
    "get_run",
    "list_builtin_templates",
    "list_runs",
    "validate_template",
]
