"""FastAPI app: REST API + static frontend."""
from __future__ import annotations

import io
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import assistant, datagen, db, pipeline
from .config import DATA_DIR

STATIC = Path(__file__).parent / "static"
EXPORTABLE = {"exceptions", "settlements", "gateway_transactions", "bank_statements", "accounting_records",
              "merchants", "bank_matches"}
REQUIRED = {"gateway": {"transaction_id", "order_id", "merchant_id", "amount", "status", "settlement_id"},
            "bank": {"bank_txn_id", "date", "description", "credit", "debit", "reference"},
            "accounting": {"journal_id", "invoice_id", "date", "amount", "type"}}


@asynccontextmanager
async def lifespan(_: FastAPI):
    if not db.has_data():
        pipeline.run("synthetic")
    yield


app = FastAPI(title="SettleSense API", version="1.0.0", lifespan=lifespan,
              description="AI-powered payment reconciliation & exception management (synthetic data).")


def rec(df: pd.DataFrame) -> list[dict]:
    return df.astype(object).where(pd.notna(df), None).to_dict("records")


class Ask(BaseModel):
    question: str


class Resolve(BaseModel):
    status: str = "RESOLVED"
    note: str | None = None


@app.get("/api/health")
def health():
    return {"status": "ok", "llm": assistant.llm_enabled()}


@app.get("/api/summary")
def summary():
    s = db.read("SELECT * FROM settlements")
    e = db.read("SELECT * FROM exceptions")
    g = db.read("SELECT COUNT(*) AS n FROM gateway_transactions").n.iloc[0]
    open_e = e[e.status == "OPEN"]
    bad = set(open_e.settlement_id)
    clean = s[~s.settlement_id.isin(bad)]
    levels = db.read("SELECT match_level, COUNT(*) AS n FROM bank_matches GROUP BY match_level")
    return {
        "transactions": int(g), "settlements": len(s),
        "reconciled_transactions": int(clean.txn_count.sum()), "total_captured_transactions": int(s.txn_count.sum()),
        "reconciliation_rate": round(len(clean) / max(len(s), 1) * 100, 2),
        "open_exceptions": len(open_e), "resolved_exceptions": int((e.status != "OPEN").sum()),
        "critical": int((open_e.priority_label == "Critical").sum()), "high": int((open_e.priority_label == "High").sum()),
        "mismatch_amount": round(float(open_e.exception_amount.sum()), 2),
        "settled_amount": round(float(s.expected_settlement.sum()), 2),
        "fees": round(float(s.fees.sum()), 2), "taxes": round(float(s.taxes.sum()), 2), "refunds": round(float(s.refunds.sum()), 2),
        "match_levels": rec(levels),
        "by_category": rec(open_e.groupby("category").agg(count=("exception_id", "count"), amount=("exception_amount", "sum")).round(2).reset_index()),
        "by_priority": rec(open_e.groupby("priority_label").size().rename("count").reset_index()),
    }


@app.get("/api/trend")
def trend():
    s = db.read("SELECT settlement_date AS day, COUNT(*) AS settlements, SUM(CASE WHEN status='MATCHED' THEN 1 ELSE 0 END) AS matched, "
                "SUM(expected_settlement) AS expected FROM settlements GROUP BY settlement_date ORDER BY settlement_date")
    e = db.read("SELECT settlement_date AS day, COUNT(*) AS exceptions, SUM(exception_amount) AS mismatch FROM exceptions "
                "WHERE status='OPEN' GROUP BY settlement_date")
    t = s.merge(e, on="day", how="left").fillna(0)
    for c in ("settlements", "matched", "expected", "exceptions", "mismatch"):
        t[c] = pd.to_numeric(t[c])
    t["rate"] = (t.matched / t.settlements * 100).round(1)
    return rec(t.round(2))


@app.get("/api/exceptions")
def exceptions(category: str | None = None, status: str | None = None, priority: str | None = None,
               merchant: str | None = None, min_amount: float | None = None, q: str | None = None,
               sort: str = "priority_score", order: str = "desc", limit: int = Query(100, le=1000), offset: int = 0):
    cols = {"priority_score", "exception_amount", "settlement_date", "anomaly_score", "category", "merchant_name", "exception_id"}
    if sort not in cols:
        raise HTTPException(400, "invalid sort column")
    where, p = ["1=1"], {}
    for col, val in (("category", category), ("status", status), ("priority_label", priority), ("merchant_id", merchant)):
        if val:
            where.append(f"{col} = :{col}"); p[col] = val
    if min_amount is not None:
        where.append("exception_amount >= :minamt"); p["minamt"] = min_amount
    if q:
        where.append("(settlement_id LIKE :q OR merchant_name LIKE :q OR exception_id LIKE :q)"); p["q"] = f"%{q}%"
    w = " AND ".join(where)
    total = int(db.read(f"SELECT COUNT(*) AS n FROM exceptions WHERE {w}", p).n.iloc[0])
    df = db.read(f"SELECT exception_id, settlement_id, merchant_id, merchant_name, category, status, settlement_date, expected_settlement, "
                 f"bank_amount, difference, exception_amount, delay_days, anomaly_score, priority_score, priority_label, likely_reason "
                 f"FROM exceptions WHERE {w} ORDER BY {sort} {'ASC' if order == 'asc' else 'DESC'} LIMIT :lim OFFSET :off",
                 {**p, "lim": limit, "off": offset})
    return {"total": total, "items": rec(df)}


@app.get("/api/exceptions/{exception_id}")
def exception_detail(exception_id: str, ai: bool = False):
    df = db.read("SELECT * FROM exceptions WHERE exception_id=:i", {"i": exception_id.upper()})
    if df.empty:
        raise HTTPException(404, "exception not found")
    row = rec(df)[0]
    sid = row["settlement_id"]
    if sid.startswith("BANK:"):
        txns = pd.DataFrame()
        bank = db.read("SELECT * FROM bank_statements WHERE bank_txn_id=:b", {"b": sid[5:]})
    else:
        txns = db.read("SELECT transaction_id, order_id, amount, payment_method, status, fee, tax, refund_amount FROM gateway_transactions "
                       "WHERE settlement_id=:s AND status <> 'FAILED' ORDER BY amount DESC LIMIT 60", {"s": sid})
        bank = db.read("SELECT b.bank_txn_id, b.date, b.description, b.credit, m.match_level FROM bank_matches m "
                       "JOIN bank_statements b ON b.bank_txn_id = m.bank_txn_id WHERE m.settlement_id=:s", {"s": sid})
    if ai:
        row["explanation"] = assistant.polish_explanation(row, row["explanation"])
    return {"exception": row, "transactions": rec(txns), "bank_entries": rec(bank), "ai_used": ai and assistant.llm_enabled()}


@app.post("/api/exceptions/{exception_id}/resolve")
def resolve(exception_id: str, body: Resolve):
    if body.status not in {"OPEN", "RESOLVED", "IGNORED"}:
        raise HTTPException(400, "status must be OPEN, RESOLVED or IGNORED")
    df = db.read("SELECT settlement_id, category FROM exceptions WHERE exception_id=:i", {"i": exception_id.upper()})
    if df.empty:
        raise HTTPException(404, "exception not found")
    sid, cat = df.settlement_id.iloc[0], df.category.iloc[0]
    db.execute("UPDATE exceptions SET status=:s, resolution_note=:n WHERE exception_id=:i", {"s": body.status, "n": body.note, "i": exception_id.upper()})
    db.execute("DELETE FROM resolutions WHERE settlement_id=:s AND category=:c", {"s": sid, "c": cat})
    if body.status != "OPEN":
        db.execute("INSERT INTO resolutions (settlement_id, category, status, note, updated_at) VALUES (:s,:c,:st,:n,:t)",
                   {"s": sid, "c": cat, "st": body.status, "n": body.note, "t": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")})
    return {"exception_id": exception_id.upper(), "status": body.status}


@app.get("/api/merchants")
def merchants():
    df = db.read("""
        SELECT m.merchant_id, m.merchant_name, m.category,
               (SELECT COUNT(*) FROM gateway_transactions g WHERE g.merchant_id = m.merchant_id) AS transactions,
               (SELECT COUNT(*) FROM settlements s WHERE s.merchant_id = m.merchant_id) AS settlements,
               (SELECT COALESCE(SUM(expected_settlement),0) FROM settlements s WHERE s.merchant_id = m.merchant_id) AS settled_amount,
               (SELECT COALESCE(AVG(delay_days),0) FROM settlements s WHERE s.merchant_id = m.merchant_id) AS avg_delay,
               (SELECT COUNT(*) FROM exceptions e WHERE e.merchant_id = m.merchant_id AND e.status='OPEN') AS open_exceptions,
               (SELECT COALESCE(SUM(exception_amount),0) FROM exceptions e WHERE e.merchant_id = m.merchant_id AND e.status='OPEN') AS amount_at_risk
        FROM merchants m""")
    df["exception_rate"] = (df.open_exceptions / df.settlements.clip(lower=1) * 100).round(1)
    df["avg_delay"] = df.avg_delay.round(2)
    return rec(df.sort_values(["exception_rate", "amount_at_risk"], ascending=False))


@app.get("/api/settlements")
def settlements(status: str | None = None, merchant: str | None = None, limit: int = Query(100, le=1000), offset: int = 0):
    where, p = ["1=1"], {}
    if status:
        where.append("status = :st"); p["st"] = status
    if merchant:
        where.append("merchant_id = :m"); p["m"] = merchant
    w = " AND ".join(where)
    total = int(db.read(f"SELECT COUNT(*) AS n FROM settlements WHERE {w}", p).n.iloc[0])
    df = db.read(f"SELECT settlement_id, merchant_name, settlement_date, bank_date, txn_count, gross, fees, taxes, refunds, expected_settlement, "
                 f"bank_amount, accounting_net, difference, delay_days, match_level, status, exception_category, anomaly_score "
                 f"FROM settlements WHERE {w} ORDER BY settlement_date DESC, settlement_id LIMIT :l OFFSET :o", {**p, "l": limit, "o": offset})
    return {"total": total, "items": rec(df)}


@app.post("/api/assistant")
def ask(body: Ask):
    if not body.question.strip():
        raise HTTPException(400, "question is empty")
    return assistant.answer(body.question)


@app.post("/api/pipeline/run")
def run_pipeline(source: str = "synthetic", seed: int = 42):
    if source not in {"synthetic", "csv"}:
        raise HTTPException(400, "source must be 'synthetic' or 'csv'")
    try:
        return pipeline.run(source, seed)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/api/upload/{kind}")
async def upload(kind: str, file: UploadFile = File(...)):
    if kind not in REQUIRED:
        raise HTTPException(400, "kind must be gateway, bank or accounting")
    df = pd.read_csv(io.BytesIO(await file.read()))
    missing = REQUIRED[kind] - set(df.columns)
    if missing:
        raise HTTPException(400, f"CSV is missing columns: {', '.join(sorted(missing))}")
    df.to_csv(DATA_DIR / datagen.FILES[kind], index=False)
    return {"saved": datagen.FILES[kind], "rows": len(df)}


@app.get("/api/export/{table}.csv")
def export(table: str):
    if table not in EXPORTABLE:
        raise HTTPException(404, "unknown table")
    buf = io.StringIO()
    db.read(f"SELECT * FROM {table}").to_csv(buf, index=False)
    buf.seek(0)
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f"attachment; filename={table}.csv"})


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
