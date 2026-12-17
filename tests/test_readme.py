"""The generated README has no placeholders or emojis and discloses how the parser labels were made."""
import importlib.util
import json
import re

from unitree import config as C


def test_readme():
    spec = importlib.util.spec_from_file_location("make_readme", C.ROOT / "scripts" / "make_readme.py")
    mk = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mk)
    out = mk.build(json.loads((C.REPORTS / "coverage.json").read_text()))
    assert "{{" not in out and "TODO" not in out and "TBD" not in out
    assert not re.search("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F]", out)
    assert "written by an LLM" in out and "not human-verified" in out
