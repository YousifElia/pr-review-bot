import pytest

from prbot.fixcheck import problems

# A small package laid out like requests: src/pkg/... ; utils imports CaseInsensitiveDict from structures.
PATH = "src/pkg/adapters.py"
OLD = "import os\n\nfrom urllib3 import HTTPResponse\n\n\ndef build(resp):\n    headers = dict(resp)\n    return headers\n"
REPO = {
    "src/pkg/__init__.py": "",
    "src/pkg/structures.py": "class CaseInsensitiveDict(dict):\n    pass\n",
    "src/pkg/utils.py": "from .structures import CaseInsensitiveDict\n\n\ndef default_headers():\n"
                        "    return CaseInsensitiveDict()\n",
    PATH: OLD,
}


def fixed(code: str) -> str:
    """OLD with line 7 replaced, the way the fixer does it (indented to match)."""
    return OLD.replace("    headers = dict(resp)\n", "".join(f"    {line}\n" for line in code.splitlines()))


def test_a_made_up_function_imported_from_the_repo_is_caught_with_a_hint():
    # What the model wrote for PR #45 of the demo repo.
    [problem] = problems(OLD, fixed("from pkg.utils import caseless_dict\nheaders = caseless_dict(resp)"),
                         PATH, REPO.get)
    assert "`caseless_dict` doesn't exist in `pkg.utils` (src/pkg/utils.py)" in problem
    assert "look close: CaseInsensitiveDict" in problem


def test_a_name_the_file_never_defines_or_imports_is_caught():
    [problem] = problems(OLD, fixed("headers = CaseInsensitiveDict(resp)"), PATH, REPO.get)
    assert "`CaseInsensitiveDict` isn't defined or imported anywhere in src/pkg/adapters.py" in problem


@pytest.mark.parametrize("code", [
    "from pkg.utils import CaseInsensitiveDict\nheaders = CaseInsensitiveDict(resp)",  # utils imports it
    "from .structures import CaseInsensitiveDict\nheaders = CaseInsensitiveDict(resp)",
    "from . import structures\nheaders = structures.CaseInsensitiveDict(resp)",
    "from collections import OrderedDict\nheaders = OrderedDict(resp)",
    "from urllib3 import HTTPHeaderDict\nheaders = HTTPHeaderDict(resp)",  # urllib3: the file already uses it
    "headers = {k.lower(): v for k, v in dict(resp).items()}",
])
def test_fixes_whose_names_all_exist_pass(code):
    assert problems(OLD, fixed(code), PATH, REPO.get) == []


@pytest.mark.parametrize("code, expected", [
    ("from collections import CaseInsensitiveDict\nheaders = CaseInsensitiveDict(resp)",
     "`CaseInsensitiveDict` doesn't exist in the standard library's `collections`"),
    ("from pkg.helpers import tidy\nheaders = tidy(resp)", "there's no module `pkg.helpers` in the repo"),
    ("import requests_toolbelt\nheaders = dict(resp)", "isn't in this repo or Python's standard library"),
    ("import no_such_stdlib_module_xyz\nheaders = dict(resp)", "isn't in this repo"),
])
def test_imports_that_do_not_exist_are_caught(code, expected):
    [problem] = problems(OLD, fixed(code), PATH, REPO.get)
    assert expected in problem


def test_code_that_parses_but_does_not_compile_is_caught():
    [problem] = problems(OLD, OLD.replace("    return headers\n", "    return headers\nreturn None\n"),
                         PATH, REPO.get)
    assert "doesn't compile" in problem


def test_names_that_were_already_undefined_are_not_blamed_on_the_fix():
    old = "def f():\n    return magic + 1\n"
    assert problems(old, old.replace("+ 1", "+ 2"), "m.py", {}.get) == []


def test_modules_that_can_define_any_name_get_the_benefit_of_the_doubt():
    repo = {**REPO, "src/pkg/lazy.py": "def __getattr__(name):\n    return name\n"}
    assert problems(OLD, fixed("from pkg.lazy import anything\nheaders = anything(resp)"), PATH, repo.get) == []
