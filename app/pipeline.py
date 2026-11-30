"""End-to-end pipeline: data -> match -> classify -> ML score -> database."""
from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd

from . import datagen, db, matching, ml
from .config import DATA_DIR


def _explain_text(e: pd.Series) -> str:
    from .assistant import deterministic_explanation
    return deterministic_explanation(e)


def run(source: str = "synthetic", seed: int = 42) -> dict:
    if source == "synthetic":
        data = datagen.generate(seed=seed)
        datagen.save_csvs(data, DATA_DIR)
    else:
        data = datagen.load_csvs(DATA_DIR)
        missing = [k for k in ("gateway", "bank", "accounting") if k not in data]
        if missing:
            raise ValueError(f"Missing CSV files in {DATA_DIR}: {', '.join(missing)}")

    res = ml.score(matching.reconcile(data))
    e = res["exceptions"]

    # keep analyst decisions across re-runs
    status, note = {}, {}
    if db.has_table("resolutions"):
        r = db.read("SELECT settlement_id, category, status, note FROM resolutions")
        for _, x in r.iterrows():
            status[(x.settlement_id, x.category)] = x.status
            note[(x.settlement_id, x.category)] = x.note
    e["status"] = [status.get((a, b), "OPEN") for a, b in zip(e.settlement_id, e.category)]
    e["resolution_note"] = [note.get((a, b)) for a, b in zip(e.settlement_id, e.category)]
    e["explanation"] = e.apply(_explain_text, axis=1)
    e["detected_at"] = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")

    for name, key in [("gateway_transactions", "gateway"), ("bank_statements", "bank"),
                      ("accounting_records", "accounting"), ("merchants", "merchants"),
                      ("settlements", "settlements"), ("exceptions", "exceptions"), ("bank_matches", "bank_matches")]:
        db.write(name, res[key] if key != "exceptions" else e)
    if not db.has_table("resolutions"):
        db.write("resolutions", pd.DataFrame(columns=["settlement_id", "category", "status", "note", "updated_at"]))
    return {"settlements": len(res["settlements"]), "exceptions": len(e), "transactions": len(res["gateway"]),
            "bank_rows": len(res["bank"])}
