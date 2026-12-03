"""Run a read-only Cypher query against the persistent IMPOSSIBLE Relate store.

    cd backend
    uv run python scripts/cypher.py "MATCH (c:Conflict) RETURN c.kind AS kind, c.detail AS detail LIMIT 10"
    uv run python scripts/cypher.py --params '{"sid": "last-truck"}' "MATCH (a:Agent {sid: $sid}) RETURN a.code, a.role"

The store is opened with ``read_only=True`` (Relate refuses every write). Relate admits
one process per store, so while the API server is running the store is locked; in that
case this tool copies the .rl file to a temporary location and queries the copy
(a point-in-time view), and says so.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

import relate

DEFAULT = Path(__file__).resolve().parents[2] / "data" / "impossible.rl"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("query")
    ap.add_argument("--db", default=str(DEFAULT))
    ap.add_argument("--params", default="{}", help="JSON object of query parameters")
    ap.add_argument("--json", action="store_true", help="print rows as JSON")
    args = ap.parse_args()
    params = json.loads(args.params)
    path = args.db
    if not Path(path).exists():
        sys.exit(f"store not found: {path} (start the backend or run scripts/demo.py first)")
    try:
        conn = relate.connect(path, read_only=True)
    except relate.OperationalError as e:
        if "locked" not in str(e):
            raise
        tmp = Path(tempfile.mkdtemp()) / "snapshot.rl"
        shutil.copy2(path, tmp)
        print(f"(store is locked by the running server - querying a point-in-time copy: {tmp})", file=sys.stderr)
        conn = relate.connect(str(tmp), read_only=True)
    try:
        rows = [r.data() for r in conn.execute(args.query, params).fetchall()]
    finally:
        conn.close()
    if args.json:
        print(json.dumps(rows, indent=2, default=str))
        return
    if not rows:
        print("(no rows)")
        return
    cols = list(rows[0].keys())
    print(" | ".join(cols))
    print("-+-".join("-" * len(c) for c in cols))
    for r in rows:
        print(" | ".join(json.dumps(r[c], default=str) if isinstance(r[c], (list, dict)) else str(r[c]) for c in cols))
    print(f"\n{len(rows)} row(s)")


if __name__ == "__main__":
    main()
