"""Offline architecture diagnostics from minimised execution telemetry.

Findings are observations or hypotheses, never inferred causal savings.
No prompts, file contents, tool arguments or network calls are required.
"""
from collections import Counter
from .execution_utility import repeated_lookup_count


def profile_execution(calls):
    calls = list(calls)
    counts = Counter(c.category for c in calls)
    failures = Counter(c.category for c in calls if c.status == "failure")
    output = Counter()
    for call in calls:
        output[call.category] += max(0, call.output_tokens_estimate)
    return {
        "calls": len(calls),
        "categories": dict(counts),
        "failures": dict(failures),
        "estimated_tool_output_tokens": dict(output),
        "repeated_lookups": repeated_lookup_count(calls),
    }


def architecture_report(traces):
    """Aggregate independent executions without conflating their state."""
    profiles = [profile_execution(calls) for calls in traces]
    categories, failures, outputs = Counter(), Counter(), Counter()
    for profile in profiles:
        categories.update(profile["categories"])
        failures.update(profile["failures"])
        outputs.update(profile["estimated_tool_output_tokens"])
    repeated = sum(p["repeated_lookups"] for p in profiles)
    total = sum(categories.values())
    findings = []
    if repeated:
        findings.append({
            "id": "repeated-lookup", "observations": repeated,
            "recommendation": "Evaluate state-validated lookup reuse; preserve fresh reads when state may change.",
            "experiment": "Compare equivalent tasks with and without lookup reuse.",
        })
    for category, tokens in outputs.most_common():
        if tokens and tokens >= 0.4 * sum(outputs.values()):
            findings.append({
                "id": "output-concentration", "category": category,
                "estimated_tokens": tokens,
                "recommendation": "Evaluate bounded or structured tool responses without losing required evidence.",
                "experiment": "Compare full and targeted outputs using independent correctness checks.",
            })
    for category, count in failures.most_common():
        if count >= 2:
            findings.append({
                "id": "recurrent-failure", "category": category, "observations": count,
                "recommendation": "Inspect tool contracts and error handling before adding reasoning retries.",
                "experiment": "Compare revised and original tool contracts on identical tasks.",
            })
    return {
        "schema_version": 1, "executions": len(profiles), "tool_calls": total,
        "categories": dict(categories), "failures": dict(failures),
        "estimated_tool_output_tokens": dict(outputs), "repeated_lookups": repeated,
        "findings": findings, "causal_savings": None,
    }
