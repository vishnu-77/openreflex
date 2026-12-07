import pytest
from types import SimpleNamespace
from openreflex.experiments import Trial, paired_trials, evaluate, minimise_trajectory
from openreflex.shortcuts import LookupReuse
from openreflex.architecture import architecture_report
from openreflex.promotion import scope_key, record_pilot, pilot_state


def test_paired_trials_and_duplicate_ids():
    rows = paired_trials([str(i) for i in range(5)],
                         lambda task, arm: Trial(True, 100 if arm == "baseline" else 80, 2))
    assert evaluate(rows)["state"] == "positive_pilot"
    with pytest.raises(ValueError):
        evaluate(rows + rows)
    with pytest.raises(ValueError):
        paired_trials(["a", "a"], lambda task, arm: Trial(True, 1, 1))


def test_minimise_preserves_protected_actions():
    result = minimise_trajectory(["read", "extra", "verify"],
                                 lambda actions: "read" in actions,
                                 protected=frozenset({"verify"}))
    assert result["actions"] == ["read", "verify"]


def test_reuse_checks_authority_state_and_principal():
    cache = LookupReuse()
    args = dict(principal="alice", operation="lookup", key="a", state_version="v1",
                authorised=lambda: True, read=lambda: [1], pure=True)
    value, reused = cache.lookup(**args)
    assert not reused
    value.append(2)
    assert cache.lookup(**args) == ([1], True)
    assert not cache.lookup(**dict(args, state_version="v2"))[1]
    assert not cache.lookup(**dict(args, principal="bob"))[1]
    with pytest.raises(PermissionError):
        cache.lookup(**dict(args, authorised=lambda: False))


def test_architecture_report_does_not_claim_savings():
    call = SimpleNamespace(category="read", status="success", fingerprint="x", output_tokens_estimate=100)
    report = architecture_report([[call, call], [call]])
    assert report["repeated_lookups"] == 1
    assert report["causal_savings"] is None


def test_scoped_negative_utility_expires():
    class Store:
        data = {}
        def set_meta(self, key, value):
            self.data[key] = value
        def get_meta(self, key):
            return self.data.get(key)
    store = Store()
    scope = scope_key("agent", "a", "b", "x", "y")
    rows = paired_trials([str(i) for i in range(5)],
                         lambda task, arm: Trial(True, 100 if arm == "baseline" else 120, 2))
    record_pilot(store, scope, rows, 100)
    assert pilot_state(store, scope, 101) == "suspended"
    assert pilot_state(store, scope, 100 + 31 * 86400) == "candidate"
