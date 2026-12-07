from openreflex.execution_utility import select_pointer


def test_selects_repeated_unambiguous_candidate():
    assert select_pointer({"src/auth.py": 3, "src/config.py": 1}, 4, set(), lambda _: True) == "src/auth.py"


def test_abstains_on_single_observation():
    assert select_pointer({"src/auth.py": 1}, 1, set(), lambda _: True) is None


def test_abstains_on_ambiguous_candidates():
    assert select_pointer({"a.py": 3, "b.py": 3}, 3, set(), lambda _: True) is None


def test_ignores_seen_and_missing_files():
    assert select_pointer({"a.py": 4, "b.py": 4}, 4, {"a.py"}, lambda _: False) is None


def test_abstains_on_weak_support_and_control_characters():
    assert select_pointer({"a.py": 2}, 4, set(), lambda _: True) is None
    assert select_pointer({"bad\npath.py": 4}, 4, set(), lambda _: True) is None
