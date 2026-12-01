"""Replay historical header-location checks against matching source inputs, without Codex."""
import hashlib
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from workbench import bench, header_index, store as st


def replay():
    results = []
    for row in st.rows("SELECT * FROM trials WHERE task IS NOT NULL ORDER BY id"):
        project = Path(row["source"])
        start = time.perf_counter()
        try:
            sample = header_index.snapshot(project)
        except (OSError, ValueError) as exc:
            results.append({"project": project.name, "skip": str(exc)})
            continue
        # Match the historical runner's frozen hash and header size cutoff.
        prior = hashlib.sha256(sample.main+b"".join(v for v in sample.headers.values() if len(v)<24000))
        if prior.hexdigest() != row["signature"] or any(len(v)>=24000 for v in sample.headers.values()):
            results.append({"project": project.name, "skip": "源码与历史样本不同"})
            continue
        actual = header_index.lookup(sample)
        elapsed = time.perf_counter()-start
        spec = json.loads(row["evidence"])
        while "sample" in spec:
            spec = spec["sample"]
        expected = spec.get("headers") or {**spec["train"], **spec["holdout"]}
        tokens, active = bench.metrics(row["task"])
        results.append(dict(project=project.name, historical_status=row["status"], historical_tokens=tokens,
                            historical_active_s=active, local_s=round(elapsed, 5), expected=len(expected),
                            matched=sum(actual.get(k)==v for k,v in expected.items()),
                            differences={k:{"old":v,"new":actual.get(k)} for k,v in expected.items()
                                         if actual.get(k)!=v}, added={k:v for k,v in actual.items() if k not in expected}))
    return results


if __name__ == "__main__":
    cases = replay()
    matched_inputs = [case for case in cases if "skip" not in case]
    known_usage = [case["historical_tokens"] for case in matched_inputs]
    summary = dict(matched_inputs=len(matched_inputs), skipped_inputs=len(cases)-len(matched_inputs),
                   historical_accepted=sum(c["historical_status"]=="accepted" for c in matched_inputs),
                   historical_tokens=sum(known_usage) if known_usage and None not in known_usage else None,
                   historical_active_s=round(sum(c["historical_active_s"] for c in matched_inputs), 2),
                   local_model_tokens=0, local_scan_s=round(sum(c["local_s"] for c in matched_inputs), 3),
                   historical_mappings=sum(c["expected"] for c in matched_inputs),
                   unchanged_mappings=sum(c["matched"] for c in matched_inputs),
                   added_mappings=sum(len(c["added"]) for c in matched_inputs))
    print(json.dumps({"summary":summary,"cases":cases}, ensure_ascii=False, indent=2))
