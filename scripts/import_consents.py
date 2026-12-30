"""Send a CSV of existing customers and their past consents to the platform (see docs/modules/import.md).

    export DPDP_API_KEY=...      # a key with the consent:admin scope
    python scripts/import_consents.py customers.csv --platform https://privacy.example.in --source "Core banking" \
        --map CIF=principal_ref --map CONSENT_DT=consented_at --date-format dd/mm/yyyy          # check only
    python scripts/import_consents.py --platform https://privacy.example.in --start IMPORT_ID    # then start it

Without --start nothing reaches the consent ledger: the file is checked and the totals are printed. The file is read
as a stream, so its size does not matter. Uses only the Python standard library.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def call(a, method: str, path: str, data: bytes | None = None, ctype: str = "application/json"):
    req = urllib.request.Request(a.platform.rstrip("/") + path, data=data, method=method,  # noqa: S310 - scheme checked
                                 headers={"Authorization": f"Bearer {a.key}", "Content-Type": ctype})
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:  # noqa: S310  # nosec B310
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (429, 502, 503, 504) and attempt < 5:
                time.sleep(2 ** attempt)
                continue
            sys.exit(f"{method} {path}: {e.code} {e.read().decode(errors='replace')}")
        except urllib.error.URLError as e:
            if attempt == 5:
                sys.exit(f"{method} {path}: {e.reason}")
            time.sleep(2 ** attempt)


def parts(path: Path, size: int):
    """Yield (part number, line of its first row, CSV bytes with the header repeated)."""
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        header = next(reader, None)
        if not header:
            sys.exit("the file is empty")
        n, rows, first, last = 1, [], 2, reader.line_num
        for row in reader:
            if not rows:
                first = last + 1
            last = reader.line_num
            rows.append(row)
            if len(rows) == size:
                yield n, first, _csv(header, rows)
                n, rows = n + 1, []
        if rows:
            yield n, first, _csv(header, rows)


def _csv(header, rows) -> bytes:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(header)
    w.writerows(rows)
    return out.getvalue().encode()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", nargs="?", type=Path)
    ap.add_argument("--platform", required=True)
    ap.add_argument("--key", default=os.environ.get("DPDP_API_KEY"))
    ap.add_argument("--name", help="defaults to the file name")
    ap.add_argument("--source", help="where the records come from, e.g. 'Core banking'")
    ap.add_argument("--map", action="append", default=[], metavar="COLUMN=FIELD")
    ap.add_argument("--date-format", default="iso", choices=["iso", "dd/mm/yyyy", "dd-mm-yyyy"])
    ap.add_argument("--default-consent-date", help="YYYY-MM-DD for rows without one; marked as assumed")
    ap.add_argument("--default-locale", default="en-IN")
    ap.add_argument("--part-rows", type=int, default=5000)
    ap.add_argument("--uploads", type=int, default=3, help="parts sent at once")
    ap.add_argument("--start", metavar="IMPORT_ID", help="start an import that was checked before")
    ap.add_argument("--accept-rejected", action="store_true", help="start although some rows were rejected")
    a = ap.parse_args()
    if not a.platform.startswith(("https://", "http://")):
        sys.exit("--platform must be an http(s) URL")
    if not a.key:
        sys.exit("--key or DPDP_API_KEY is required")
    if a.start:
        imp = call(a, "GET", f"/v1/imports/{a.start}")
        body = {"parts": imp["parts"]["total"], "accept_rejected": a.accept_rejected}
        call(a, "POST", f"/v1/imports/{a.start}/start", json.dumps(body).encode())
        while (imp := call(a, "GET", f"/v1/imports/{a.start}"))["status"] == "running":
            print(f"{imp['parts']['applied']} of {imp['parts']['total']} parts applied", file=sys.stderr)
            time.sleep(5)
        print(json.dumps({k: imp[k] for k in ("import_id", "status", "result", "last_error")}, indent=2))
        return 0 if imp["status"] == "completed" else 1
    if not a.file or not a.source:
        sys.exit("give a file and --source, or --start IMPORT_ID")
    options = {"mapping": dict(m.split("=", 1) for m in a.map), "date_format": a.date_format, "default_locale": a.default_locale,
               "default_consented_at": a.default_consent_date}
    imp = call(a, "POST", "/v1/imports", json.dumps({"name": a.name or a.file.name, "source_system": a.source,
                                                     "options": options}).encode())
    iid, t0 = imp["import_id"], time.monotonic()

    def send(p):
        return call(a, "PUT", f"/v1/imports/{iid}/parts/{p[0]}?first_line={p[1]}", p[2], "text/csv")
    source, waiting = parts(a.file, a.part_rows), []
    with ThreadPoolExecutor(a.uploads) as pool:
        for p in source:  # keep only a few parts in memory
            waiting.append(pool.submit(send, p))
            if len(waiting) >= a.uploads * 2:
                waiting.pop(0).result()
        for w in waiting:
            w.result()
    imp = call(a, "GET", f"/v1/imports/{iid}")
    print(json.dumps({"import_id": iid, "parts": imp["parts"]["total"], **imp["checked"],
                      "seconds": round(time.monotonic() - t0, 1)}, indent=2))
    print(f"\nNothing has been imported yet. Rejected rows: GET /v1/imports/{iid}/issues?format=csv\n"
          f"To import: python scripts/import_consents.py --platform {a.platform} --start {iid}"
          + (" --accept-rejected" if imp["checked"]["rejected"] else ""), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
