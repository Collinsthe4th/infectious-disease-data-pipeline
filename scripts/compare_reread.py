"""Dry run of a re-read: read every report again with the current parser and compare the national figures
with what the database holds. Nothing in the database is changed.

    python scripts/compare_reread.py OUT_DIR [LASSA | OTHERS]

Writes OUT_DIR/reread_diff_<group>.csv with one row per report whose result would change:
week_changed, value_changed, field_added, field_removed, now_fails (figures stored but the report no longer
reads) or now_reads (a report in the manual queue that the parser can now read). The Lassa state table
(read by OCR) is skipped: only the national figures are compared.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pandas as pd
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.common.config import get_settings  # noqa: E402
from src.extraction import extract as ex  # noqa: E402
from src.ingestion.http import PoliteSession  # noqa: E402
from src.storage.db import get_engine  # noqa: E402

FIELDS = ["suspected", "confirmed", "deaths", "cum_suspected", "cum_confirmed", "cum_deaths"]
ex._ocr_state_rows = lambda *a, **k: ([], None, None)  # national figures only, no OCR


def main(out: Path, group: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    cond = "d.disease_hint = 'LASSA'" if group == "LASSA" else "d.disease_hint <> 'LASSA'"
    with get_engine().connect() as conn:
        docs = pd.read_sql(text(f"""
            SELECT d.document_id, d.sha256, d.disease_hint, d.listing_title, d.listing_date, d.source_url,
                   d.processing_status, d.is_synthetic
              FROM raw.documents d
             WHERE NOT d.is_synthetic AND d.source_url IS NOT NULL AND {cond}
               AND d.processing_status IN ('parsed', 'manual_queue', 'parse_failed')
               AND COALESCE(d.status_reason, '') NOT LIKE 'outside study period%'
             ORDER BY d.document_id"""), conn)
        stored = pd.read_sql(text(f"""
            SELECT r.document_id, r.report_code, w.epi_year, w.epi_week,
                   {", ".join(f"f.{c}" for c in FIELDS)}
              FROM curated.dim_source_report r
              JOIN curated.dim_epi_week w ON w.week_id = r.week_id
              LEFT JOIN curated.fact_weekly_cases f ON f.report_id = r.report_id AND f.week_id = r.week_id
                   AND f.location_id = (SELECT location_id FROM curated.dim_location WHERE admin_level = 0 LIMIT 1)
             WHERE NOT r.is_synthetic"""), conn)
    s = get_settings()
    session = PoliteSession(user_agent=s.user_agent, delay_s=1.5, timeout_s=60, max_retries=2, backoff_base_s=5)
    rows = []
    tmp = Path(tempfile.mkdtemp())
    for i, d in enumerate(docs.itertuples(), 1):
        before = stored[stored["document_id"] == d.document_id]
        old = before.iloc[0] if len(before) else None
        base = {"disease": d.disease_hint, "sha": d.sha256[:8], "listing_title": d.listing_title,
                "status_before": d.processing_status, "report_before": old["report_code"] if old is not None else "",
                "week_before": f"{int(old['epi_year'])}-W{int(old['epi_week']):02d}" if old is not None else ""}
        try:
            path = tmp / f"{d.sha256[:16]}.pdf"
            path.write_bytes(session.get(d.source_url).content)
            doc = {"listing_title": d.listing_title, "disease_hint": d.disease_hint, "sha256": d.sha256,
                   "listing_date": d.listing_date, "is_synthetic": False}
            results = ex.extract_document(doc, path, {})
            path.unlink(missing_ok=True)
        except ex.ExtractionError as exc:
            if old is not None and any(pd.notna(old[f]) for f in FIELDS):
                rows.append({**base, "kind": "now_fails", "detail": str(exc)[:200]})
            continue
        except Exception as exc:  # download problem: report it, do not guess
            rows.append({**base, "kind": "check_failed", "detail": f"{type(exc).__name__}: {exc}"[:200]})
            continue
        r = results[0]
        df = r.rows
        nat = df[df["location_raw"].astype(str).str.lower().isin(["national", "nigeria", "total"])] \
            if "location_raw" in df else df
        new = nat.iloc[0].to_dict() if len(nat) else {}
        week_after = f"{r.epi_year}-W{int(r.epi_week):02d}"
        base.update({"report_after": r.report_code, "week_after": week_after})
        if old is None:
            rows.append({**base, "kind": "now_reads", "detail": ", ".join(f"{f}={new[f]}" for f in FIELDS
                                                                         if pd.notna(new.get(f)))})
            continue
        if week_after != base["week_before"]:
            rows.append({**base, "kind": "week_changed", "detail": ""})
        for f in FIELDS:
            a, b = old[f], new.get(f)
            a = None if pd.isna(a) else float(a)
            if isinstance(b, str) and b.strip():
                try:
                    b = float(b.replace(",", ""))
                except ValueError:  # left raw for rule 2, which holds it back for review
                    if a is not None:
                        rows.append({**base, "kind": "would_be_held_back", "field": f, "before": a, "after": b[:60]})
                    continue
            b = None if b is None or (isinstance(b, float) and pd.isna(b)) or b == "" else float(b)
            if a == b:
                continue
            kind = "field_added" if a is None else "field_removed" if b is None else "value_changed"
            rows.append({**base, "kind": kind, "field": f, "before": a, "after": b})
        if i % 25 == 0:
            print(f"{i}/{len(docs)} checked, {len(rows)} differences so far", flush=True)
    diff = pd.DataFrame(rows)
    diff.to_csv(out / f"reread_diff_{group}.csv", index=False)
    print(f"\n{len(docs)} reports checked")
    if len(diff):
        print(diff.groupby(["disease", "kind"]).size().to_string())


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else "OTHERS")
