"""Print the hand labels as a readable review sheet (so a human can agree or disagree line by line).

    python scripts/show_gold.py            # all cases
    python scripts/show_gold.py f06 t05    # only these case ids
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(errors="replace")

from app.evaluation.gold import load_gold  # noqa: E402


def main() -> None:
    meta, cases = load_gold()
    want = set(sys.argv[1:])
    print("labeller:", meta["labeller"], "\n")
    for c in cases:
        if want and c["case_id"] not in want:
            continue
        g = c["labels"]
        print(f"[{c['case_id']}] {c['split']:5} {c['engine']:9} {c['prompt_id'].split(':')[-1]:>3} {c['intent']:19} "
              f"{'AMBIGUOUS' if c['ambiguous'] else ''}")
        print(f"    LABEL: status={g['kasparro_status']}  negative={g['negative']}  own-domain-cited={g['own_domain_cited']}  "
              f"look-alike={g['lookalike_named']}  competitors={g['competitors'] or '-'}")
        for e in c["evidence"]:
            print(f"    {e['label']:14} \"{e['excerpt']}\"")
        print(f"    WHY: {c['notes']}\n")


if __name__ == "__main__":
    main()
