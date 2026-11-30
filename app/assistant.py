"""Reconciliation assistant.

Design rule: Python/SQL do every calculation, rules + ML classify, the LLM (optional) only
*explains or phrases* results that are already computed. Without an LLM key everything still works.
 - Data questions  -> parameterised SQL templates (safe, no free-form SQL execution)
 - Policy questions -> RAG: TF-IDF retrieval over docs/kb/*.md (+ LLM answer if configured)
"""
from __future__ import annotations

import re
from functools import lru_cache

import httpx
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from . import db
from .config import KB_DIR, LLM_API_KEY, LLM_BASE_URL, LLM_MODEL
from .matching import inr

CATS = {"MISSING_SETTLEMENT": "Missing settlement", "DUPLICATE_BANK_TRANSACTION": "Duplicate bank credit",
        "AMOUNT_MISMATCH": "Amount mismatch", "REFUND_MISMATCH": "Refund mismatch",
        "ACCOUNTING_MISMATCH": "Accounting mismatch", "UNRECONCILED_BANK_ENTRY": "Unreconciled bank entry",
        "DELAYED_SETTLEMENT": "Delayed settlement"}


def deterministic_explanation(e) -> str:
    cat = e["category"]
    if cat == "UNRECONCILED_BANK_ENTRY":
        t = f"{e['likely_reason']} Trace the remitter before booking it. "
    else:
        t = (f"Settlement {e['settlement_id']} ({e['merchant_name']}): the gateway expects {inr(e['expected_settlement'])} "
             f"(gross {inr(e['gross'])} - fees {inr(e['fees'])} - GST {inr(e['taxes'])} - refunds {inr(e['refunds'])}). ")
        if e["bank_amount"] is None or pd.isna(e["bank_amount"]):
            t += "No bank credit was found. "
        else:
            t += f"The bank credited {inr(e['bank_amount'])}, a difference of {inr(e['difference'])}. "
        t += f"{e['likely_reason']} "
        if e.get("secondary_note") and isinstance(e["secondary_note"], str):
            t += f"Also: {e['secondary_note']} "
    t += f"Priority {e['priority_label']} (score {e['priority_score']}, anomaly {e['anomaly_score']})."
    return t.strip()


# ---------------------------------------------------------------- LLM (optional)
def llm_enabled() -> bool:
    return bool(LLM_API_KEY)


def _llm(system: str, user: str) -> str | None:
    if not llm_enabled():
        return None
    try:
        r = httpx.post(f"{LLM_BASE_URL.rstrip('/')}/chat/completions", timeout=30,
                       headers={"Authorization": f"Bearer {LLM_API_KEY}"},
                       json={"model": LLM_MODEL, "temperature": 0.2,
                             "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"].strip()
    except Exception:
        return None


def polish_explanation(e: dict, base: str) -> str:
    out = _llm("You explain payment reconciliation exceptions to finance teams. Use ONLY the figures supplied. "
               "Never recompute or invent numbers. Write 3-4 plain sentences and end with one recommended next step.",
               f"Computed facts (JSON): {e}\n\nDraft explanation: {base}")
    return out or base


# ---------------------------------------------------------------- RAG
@lru_cache(maxsize=1)
def _kb():
    chunks = []
    for f in sorted(KB_DIR.glob("*.md")):
        title = ""
        for block in re.split(r"\n(?=#{1,2} )", f.read_text(encoding="utf-8")):
            lines = block.strip().splitlines()
            if not lines:
                continue
            head = lines[0].lstrip("# ").strip()
            if lines[0].startswith("# "):
                title = head
                continue
            chunks.append({"source": f"{f.name} - {head}", "text": " ".join(lines[1:]), "head": head, "title": title})
    vec = TfidfVectorizer(stop_words="english", ngram_range=(1, 2))
    mat = vec.fit_transform([f"{c['title']} {c['head']} {c['text']}" for c in chunks])
    return chunks, vec, mat


def rag(question: str, k: int = 2):
    chunks, vec, mat = _kb()
    sims = cosine_similarity(vec.transform([question]), mat).ravel()
    top = [i for i in sims.argsort()[::-1][:k] if sims[i] > 0.08]
    return [chunks[i] for i in top]


# ---------------------------------------------------------------- intents
def _num(q: str):
    m = re.search(r"(\d[\d,]*\.?\d*)\s*(k|l|lakh|lakhs|lac|cr|crore)?\b", q.lower())
    if not m:
        return None
    v = float(m.group(1).replace(",", ""))
    return v * {"k": 1e3, "l": 1e5, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "cr": 1e7, "crore": 1e7}.get(m.group(2), 1)


def _table(df: pd.DataFrame):
    return df.astype(object).where(pd.notna(df), None).to_dict("records")


def answer(question: str) -> dict:
    q = question.strip()
    ql = q.lower()
    sid = re.search(r"SETL_M\d{4}_\d{8}", q, re.I)
    eid = re.search(r"EXC-\d{4}", q, re.I)
    tx = re.search(r"\bTX\d{6}\b", q, re.I)

    def ok(text, df=None, sql=None, sources=None, mode="sql"):
        return {"answer": text, "table": _table(df) if df is not None else None, "sql": sql, "sources": sources, "mode": mode}

    # explain one exception
    key = None
    if eid:
        key = ("exception_id", eid.group(0).upper())
    elif sid:
        key = ("settlement_id", sid.group(0).upper())
    elif tx:
        r = db.read("SELECT settlement_id FROM gateway_transactions WHERE transaction_id=:t", {"t": tx.group(0).upper()})
        if len(r) and r.settlement_id.iloc[0]:
            key = ("settlement_id", r.settlement_id.iloc[0])
    elif re.search(r"(explain|why).*(top|highest|largest|biggest|critical|priority)", ql):
        r = db.read("SELECT exception_id FROM exceptions WHERE status='OPEN' ORDER BY priority_score DESC LIMIT 1")
        if len(r):
            key = ("exception_id", r.exception_id.iloc[0])
    if key:
        df = db.read(f"SELECT * FROM exceptions WHERE {key[0]}=:v ORDER BY priority_score DESC", {"v": key[1]})
        if len(df):
            row = df.iloc[0]
            base = row["explanation"]
            text = polish_explanation(row.astype(object).where(pd.notna(row), None).to_dict(), base)
            return ok(text, df[["exception_id", "category", "expected_settlement", "bank_amount", "difference", "priority_label"]],
                      f"SELECT * FROM exceptions WHERE {key[0]} = '{key[1]}'", mode="llm" if text != base else "rules")
        s = db.read("SELECT * FROM settlements WHERE settlement_id=:v", {"v": key[1]}) if key[0] == "settlement_id" else pd.DataFrame()
        if len(s):
            return ok(f"{key[1]} is fully reconciled: the bank credit of {inr(s.bank_amount.iloc[0])} matches the expected "
                      f"settlement of {inr(s.expected_settlement.iloc[0])} and the accounting records agree.")
        return ok(f"I couldn't find {key[1]} in the reconciliation database.")

    # unresolved above N
    if re.search(r"(above|over|greater|more than|exceed|>)", ql) and _num(q) is not None:
        n = _num(q)
        df = db.read("SELECT exception_id, settlement_id, merchant_name, category, exception_amount, priority_label FROM exceptions "
                     "WHERE status='OPEN' AND exception_amount > :n ORDER BY exception_amount DESC LIMIT 25", {"n": n})
        tot = df.exception_amount.sum() if len(df) else 0
        return ok(f"{len(df)} open exceptions above {inr(n)}, together {inr(tot)}." if len(df) else f"No open exceptions above {inr(n)}.",
                  df, f"SELECT ... FROM exceptions WHERE status = 'OPEN' AND exception_amount > {n:g} ORDER BY exception_amount DESC")
    if "merchant" in ql and re.search(r"(most|top|worst|problem|highest|risk|exception)", ql):
        df = db.read("SELECT merchant_name, COUNT(*) AS exceptions, ROUND(CAST(SUM(exception_amount) AS NUMERIC),2) AS amount_at_risk, "
                     "ROUND(CAST(AVG(priority_score) AS NUMERIC),2) AS avg_priority FROM exceptions WHERE status='OPEN' AND merchant_id IS NOT NULL "
                     "GROUP BY merchant_name ORDER BY exceptions DESC, amount_at_risk DESC LIMIT 5")
        top = df.iloc[0]
        return ok(f"{top.merchant_name} has the most open exceptions ({int(top.exceptions)}, {inr(top.amount_at_risk)} at risk).", df,
                  "SELECT merchant_name, COUNT(*) FROM exceptions WHERE status='OPEN' GROUP BY merchant_name ORDER BY COUNT(*) DESC")
    if re.search(r"(category|categories|type|breakdown|by reason)", ql):
        df = db.read("SELECT category, COUNT(*) AS exceptions, ROUND(CAST(SUM(exception_amount) AS NUMERIC),2) AS amount FROM exceptions "
                     "WHERE status='OPEN' GROUP BY category ORDER BY amount DESC")
        return ok(f"Open exceptions fall into {len(df)} categories; {CATS.get(df.category.iloc[0], df.category.iloc[0])} carries the most money.", df,
                  "SELECT category, COUNT(*), SUM(exception_amount) FROM exceptions WHERE status='OPEN' GROUP BY category")
    if "delay" in ql:
        df = db.read("SELECT settlement_id, merchant_name, delay_days, expected_settlement FROM settlements WHERE delay_days > 1 ORDER BY delay_days DESC LIMIT 15")
        return ok(f"{len(df)} settlements arrived more than one day late." if len(df) else "No delayed settlements found.", df,
                  "SELECT ... FROM settlements WHERE delay_days > 1 ORDER BY delay_days DESC")
    if re.search(r"(critical|high priority|highest priority|riskiest|most urgent|prioriti)", ql):
        df = db.read("SELECT exception_id, merchant_name, category, exception_amount, priority_score, priority_label FROM exceptions "
                     "WHERE status='OPEN' ORDER BY priority_score DESC LIMIT 8")
        return ok("Highest-priority open exceptions, ranked by amount impact, anomaly score, severity, merchant risk and delay.", df,
                  "SELECT ... FROM exceptions WHERE status = 'OPEN' ORDER BY priority_score DESC LIMIT 8")
    if re.search(r"(summary|overview|reconciliation rate|how many|status|total)", ql):
        k = db.read("SELECT (SELECT COUNT(*) FROM settlements) AS settlements, (SELECT COUNT(*) FROM settlements WHERE status='MATCHED') AS matched, "
                    "(SELECT COUNT(*) FROM exceptions WHERE status='OPEN') AS open_exceptions, "
                    "(SELECT COALESCE(SUM(exception_amount),0) FROM exceptions WHERE status='OPEN') AS amount_at_risk").iloc[0]
        return ok(f"{int(k.matched)} of {int(k.settlements)} settlements reconcile cleanly ({k.matched / max(k.settlements, 1):.1%}). "
                  f"{int(k.open_exceptions)} exceptions are open with {inr(k.amount_at_risk)} at risk.", sql="SELECT COUNT(*) ... FROM settlements, exceptions")

    # policy / how-to -> RAG
    hits = rag(q)
    if hits:
        ctx = "\n\n".join(f"[{h['source']}]\n{h['text']}" for h in hits)
        text = _llm("Answer using ONLY the context. If the context lacks the answer, say so. Be concise.", f"Context:\n{ctx}\n\nQuestion: {q}")
        mode = "rag+llm"
        if not text:
            text, mode = hits[0]["text"], "rag"
        return ok(text, sources=[h["source"] for h in hits], mode=mode)
    return ok("I can answer questions about open exceptions, merchants, delays and categories, explain a specific settlement or "
              "exception (e.g. EXC-0001), and look up fee, refund and settlement policy. Try: 'Show unresolved mismatches above 10,000'.", mode="help")
