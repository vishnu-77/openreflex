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


def test_active_associations_deduplicates_and_expires(tmp_path):
    from types import SimpleNamespace
    from openreflex.execution_utility import active_associations, file_digest

    for path in ("a.py", "b.py"):
        (tmp_path / path).write_text(path)
    now = 100 * 86400
    digests = {p: file_digest(tmp_path, p) for p in ("a.py", "b.py")}
    def experience(identifier, created_at):
        return SimpleNamespace(execution_id=identifier, status="success",
                               created_at=created_at, files=list(digests),
                               file_digests=digests)
    fresh = experience("fresh", now)
    history = [fresh, fresh, experience("expired", 0), experience("second", now)]
    assert active_associations(history, tmp_path, "a.py", now) == ({"b.py": 2}, 2)
    (tmp_path / "b.py").write_text("changed")
    assert active_associations(history, tmp_path, "a.py", now) == ({}, 2)


def test_comparative_utility_requires_correctness_and_observations():
    from openreflex.execution_utility import comparative_utility

    pair = dict(baseline_correct=True, treatment_correct=True,
                baseline_tokens=1000, treatment_tokens=800,
                baseline_seconds=10, treatment_seconds=9)
    assert comparative_utility([pair])["state"] == "insufficient"
    assert comparative_utility([pair] * 5)["state"] == "positive_pilot"
    assert comparative_utility([dict(pair, treatment_correct=False)] * 5)["state"] == "unqualified"
    assert comparative_utility([dict(pair, treatment_seconds=11)] * 5)["state"] == "nonpositive"
