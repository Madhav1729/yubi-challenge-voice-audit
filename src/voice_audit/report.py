"""Summary statistics and a self-contained HTML report for compliance reviewers."""
from __future__ import annotations

import html
import json
from collections import Counter
from pathlib import Path

from .policy import EffectivePolicy
from .runner import AuditResult


def percentile(values: list[int], q: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = min(len(s) - 1, max(0, round(q * (len(s) - 1))))
    return s[k]


def summarize(res: AuditResult, policies: dict[str, EffectivePolicy]) -> dict:
    status = Counter(v.status for v in res.verdicts)
    rules = Counter(f.rule_id for v in res.verdicts for f in v.findings)
    by_lender: dict[str, Counter] = {}
    for v in res.verdicts:
        by_lender.setdefault(v.lender_id, Counter())[v.status] += 1
    lat = res.latencies_ns
    n = len(res.verdicts)
    return {
        "lines_read": res.lines_read,
        "verdicts": n,
        "duplicates_skipped": res.duplicates,
        "quarantined": len(res.quarantine),
        "accounting_ok": res.lines_read == n + res.duplicates + len(res.quarantine),
        "status": dict(sorted(status.items())),
        "findings_by_rule": dict(sorted(rules.items())),
        "status_by_lender": {k: dict(sorted(c.items())) for k, c in sorted(by_lender.items())},
        "policies": {k: {"hash": p.policy_hash, "chain": list(p.chain)} for k, p in sorted(policies.items())},
        "perf": {
            "wall_s": round(res.wall_s, 3),
            "ingest_s": round(res.ingest_s, 3),
            "audit_s": round(res.audit_s, 3),
            "calls_per_s": round(n / res.wall_s, 1) if res.wall_s else None,
            "per_call_latency_us": {"p50": round(percentile(lat, 0.50) / 1e3, 1),
                                    "p99": round(percentile(lat, 0.99) / 1e3, 1),
                                    "max": round(max(lat) / 1e3, 1) if lat else 0.0},
        },
    }


_CSS = """
body{font:14px/1.45 system-ui,sans-serif;margin:24px auto;max-width:1100px;color:#1f2328;padding:0 16px}
h1{font-size:22px}h2{font-size:17px;margin-top:28px}
table{border-collapse:collapse;width:100%;margin:8px 0}td,th{border-bottom:1px solid #d0d7de;padding:6px 8px;
text-align:left;vertical-align:top}th{background:#f6f8fa}
.k{display:inline-block;margin:0 18px 8px 0}.k b{display:block;font-size:20px}
.CRITICAL{color:#b42318;font-weight:600}.HIGH{color:#b54708;font-weight:600}.MEDIUM{color:#7a5af8}.LOW{color:#57606a}
.ev{font-family:ui-monospace,monospace;background:#fff8c5;padding:1px 4px}
.FLAG{color:#b42318;font-weight:600}.REVIEW{color:#7a5af8;font-weight:600}
@media (prefers-color-scheme:dark){body{background:#0d1117;color:#e6edf3}th{background:#161b22}
td,th{border-color:#30363d}.ev{background:#3b2f00}}
"""


def write_html(res: AuditResult, summary: dict, path: str | Path, limit: int = 300) -> None:
    e = html.escape
    rows = []
    shown = [v for v in res.verdicts if v.status != "PASS"][:limit]
    for v in shown:
        fs = "<br>".join(
            f'<span class="{f.severity.value}">{f.severity.value}</span> {e(f.rule_id)}'
            f'{" (review, conf " + str(f.confidence) + ")" if f.needs_review else ""}'
            f' — {"turn " + str(f.turn_index) if f.turn_index is not None else "call"}: '
            f'<span class="ev">{e(f.evidence)}</span>' for f in v.findings)
        rows.append(f'<tr><td>{e(v.call_id)}</td><td>{e(v.lender_id)}</td>'
                    f'<td class="{v.status}">{v.status}</td><td>{fs}</td></tr>')
    rule_rows = "".join(f"<tr><td>{e(r)}</td><td>{c}</td></tr>" for r, c in summary["findings_by_rule"].items())
    q_rows = "".join(f"<tr><td>{q.line_no}</td><td>{e(q.call_id or '')}</td><td>{e(q.reason)}</td></tr>"
                     for q in res.quarantine[:100])
    st = summary["status"]
    doc = f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Voice Agent Compliance Audit</title><style>{_CSS}</style></head><body>
<h1>Voice Agent Compliance Audit</h1>
<div><span class="k"><b>{summary['verdicts']:,}</b>calls audited</span>
<span class="k"><b>{st.get('FLAG', 0):,}</b>flagged</span>
<span class="k"><b>{st.get('REVIEW', 0):,}</b>sent to review</span>
<span class="k"><b>{st.get('PASS', 0):,}</b>passed</span>
<span class="k"><b>{summary['quarantined']:,}</b>quarantined</span>
<span class="k"><b>{summary['perf']['calls_per_s'] or 0:,.0f}</b>calls/s</span></div>
<h2>Findings by rule</h2><table><tr><th>Rule</th><th>Findings</th></tr>{rule_rows}</table>
<h2>Calls needing attention (first {len(shown)})</h2>
<table><tr><th>Call</th><th>Lender</th><th>Status</th><th>Findings &amp; evidence</th></tr>{''.join(rows)}</table>
<h2>Quarantined input (first 100)</h2>
<table><tr><th>Line</th><th>Call</th><th>Reason</th></tr>{q_rows}</table>
<p>Policies: {e(json.dumps(summary['policies']))}</p>
</body></html>"""
    Path(path).write_text(doc, encoding="utf-8")
