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


def test_fingerprint_drift_and_boundary(tmp_path):
    from openreflex.execution_utility import file_digest, fingerprints_match

    root = tmp_path / "repo"
    root.mkdir()
    file = root / "a.py"
    file.write_text("original")
    digest = file_digest(root, "a.py")
    assert digest is not None
    assert fingerprints_match(root, {"a.py": digest}, ["a.py"])
    file.write_text("changed")
    assert not fingerprints_match(root, {"a.py": digest}, ["a.py"])
    assert not fingerprints_match(root, {}, ["a.py"])
    (tmp_path / "outside").write_text("private")
    assert file_digest(root, "../outside") is None
    assert file_digest(root, "a.py", max_bytes=1) is None


def test_repeated_lookups_reset_on_other_operations():
    from types import SimpleNamespace
    from openreflex.execution_utility import repeated_lookup_count

    read = SimpleNamespace(category="read", status="success", fingerprint="x")
    edit = SimpleNamespace(category="edit", status="success", fingerprint="y")
    failed = SimpleNamespace(category="read", status="failure", fingerprint="x")
    assert repeated_lookup_count([read, read, edit, read, failed, read]) == 1
