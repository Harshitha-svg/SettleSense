# SettleSense: AI-powered payment reconciliation & exception management

Compares **payment-gateway transactions**, **bank settlements** and **accounting records**, finds what doesn't match, classifies and ranks each exception, and explains it in plain language. Built on **synthetic, Razorpay-inspired data**. It is not connected to or affiliated with Razorpay.

```
Gateway CSV ─┐
Bank CSV ────┼─► ingest ─► normalise ─► matching (exact → amount+date → fuzzy) ─► settlement maths
Ledger CSV ──┘                                                                   (gross−fees−GST−refunds)
                                                                                         │
        Power BI / CSV export ◄─ SQLite / PostgreSQL ◄─ priority score ◄─ Isolation Forest ◄─ exception rules
                                         │
                       FastAPI ─► Glass UI + Assistant (SQL templates + RAG + optional LLM)
```

**Rule of the design:** Python/SQL do all calculations, rules and ML classify, and the LLM (optional) only words the already-computed result.

## What's inside

| Area | Implementation |
|---|---|
| Synthetic data | `app/datagen.py`: 12 merchants, ~1,500 payments, bank credits, ledger journals, with injected problems |
| Matching | `app/matching.py`: L1 exact reference, L2 amount+date (unique candidate), L3 RapidFuzz on bank description, then settlement-level expected vs actual |
| Exceptions (7) | Missing settlement, duplicate bank credit, amount mismatch, refund mismatch, accounting mismatch, unreconciled bank entry, delayed settlement |
| Reason finder | Tests deterministic hypotheses: extra fee + 18% GST, one payment left out of the batch, full/half refund difference |
| ML | `app/ml.py`: Isolation Forest anomaly score (0–1), saved to `models/anomaly_model.pkl` |
| Prioritisation | Score = 0.30 amount impact + 0.25 anomaly + 0.20 severity + 0.15 merchant risk + 0.10 delay → Critical / High / Medium / Low |
| Assistant | `app/assistant.py`: safe SQL templates for data questions, TF-IDF RAG over `docs/kb/*.md` for policy questions, optional LLM wording |
| API | FastAPI, docs at `/docs` |
| UI | `app/static/`: dark blue glassmorphism, no build step |
| Tests | `tests/test_smoke.py` |

## 1. Run in VS Code (no Docker)

Prerequisites: Python 3.11+ and VS Code with the Python extension.

1. Unzip, then **File → Open Folder…** and choose `settlesense`.
2. Open a terminal (**Terminal → New Terminal**) and create a virtual environment:
   - Windows (PowerShell): `py -m venv .venv` then `.venv\Scripts\Activate.ps1`
     (if blocked: `Set-ExecutionPolicy -Scope Process Bypass`)
   - macOS/Linux: `python3 -m venv .venv` then `source .venv/bin/activate`
3. `pip install -r requirements.txt`
4. Press `Ctrl+Shift+P` → **Python: Select Interpreter** → pick `.venv`.
5. Start the app: `uvicorn app.main:app --reload --port 8000`
   or press **F5** (the included launch config "SettleSense (FastAPI, reload)").
6. Open http://localhost:8000. On first start the pipeline generates data and reconciles it automatically (about 5 seconds). SQLite is used, so no database setup is needed.
7. Optional tests: `pip install pytest` then `pytest -q`.

The UI loads Chart.js and Google Fonts from CDNs, so the machine needs internet access for charts and fonts.

## 2. Run with Docker

Install Docker Desktop, then in the project folder:

```bash
cp .env.example .env          # Windows: copy .env.example .env   (edit POSTGRES_PASSWORD)
docker compose up --build
```

Open http://localhost:8000. This starts the app plus PostgreSQL 16 (port 5432 is published so Power BI or DBeaver can connect; remove that mapping in production).

Useful commands: `docker compose up -d --build` (background), `docker compose logs -f api`, `docker compose down` (stop), `docker compose down -v` (stop and wipe data).

App only, with SQLite:
```bash
docker build -t settlesense .
docker run -p 8000:8000 settlesense
```

## 3. Deploy on AWS

### Option A: one EC2 server with Docker Compose (simplest)

1. **EC2 → Launch instance**: Ubuntu 24.04, `t3.small` (2 GB RAM is plenty), create or select a key pair.
2. **Security group** inbound rules: SSH (22) from *your IP only*; Custom TCP 8000 from your IP (or `0.0.0.0/0` for a public demo).
3. Copy the project (run on your computer):
   ```bash
   scp -i your-key.pem settlesense.zip ubuntu@<EC2_PUBLIC_IP>:~
   ssh -i your-key.pem ubuntu@<EC2_PUBLIC_IP>
   ```
4. On the server:
   ```bash
   sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 unzip
   sudo usermod -aG docker ubuntu && newgrp docker
   unzip settlesense.zip && cd settlesense
   cp .env.example .env && nano .env          # set a strong POSTGRES_PASSWORD (and LLM_API_KEY if you want AI wording)
   docker compose up -d --build
   ```
5. Open `http://<EC2_PUBLIC_IP>:8000`.
6. Before sharing it publicly: remove the `5432:5432` line in `docker-compose.yml`, and put HTTPS in front (an Application Load Balancer with an ACM certificate, or Caddy/nginx on the instance). **This app has no login**, so keep it restricted by security group or add authentication first.
7. Stop billing when finished: terminate the instance and release any Elastic IP.

### Option B: managed container (ECR + ECS Express Mode)

AWS App Runner stopped accepting new customers on 30 April 2026 and recommends Amazon ECS Express Mode instead, so this path uses ECS.

1. Create an ECR repository and push the image (replace `REGION` and `ACCOUNT_ID`):
   ```bash
   aws ecr create-repository --repository-name settlesense --region REGION
   aws ecr get-login-password --region REGION | docker login --username AWS --password-stdin ACCOUNT_ID.dkr.ecr.REGION.amazonaws.com
   docker build -t settlesense .
   docker tag settlesense:latest ACCOUNT_ID.dkr.ecr.REGION.amazonaws.com/settlesense:latest
   docker push ACCOUNT_ID.dkr.ecr.REGION.amazonaws.com/settlesense:latest
   ```
2. (Recommended) Create an **RDS for PostgreSQL** instance (`db.t4g.micro`) in the same VPC. Without it the app falls back to SQLite inside the container, which is wiped on every redeploy.
3. In the **ECS console**, create an **Express Mode** service from that image: container port `8000`, health-check path `/api/health`, and environment variables `DATABASE_URL=postgresql+psycopg2://USER:PASSWORD@RDS_ENDPOINT:5432/DBNAME` (store the password in Secrets Manager) plus the optional `LLM_*` variables. Allow the service's security group to reach RDS on port 5432.
4. Open the service URL that ECS shows.

Exact console screens change over time, so follow the current ECS Express Mode guide in the AWS docs if a step differs.

## 4. Power BI

- **CSV:** in the app open *Data & API* and download `exceptions`, `settlements`, `merchants` etc., then **Get Data → Text/CSV**.
- **PostgreSQL (Docker setup):** Get Data → PostgreSQL database → server `localhost:5432`, database `settlesense`, user `settle`. Optional ready-made views are in `sql/schema.sql` (`v_daily_reconciliation`, `v_merchant_exceptions`, `v_priority_queue`).
- Suggested pages: Overview (reconciliation rate, daily trend), Exceptions by category, Merchant analytics, Settlement analytics (expected vs actual, delays, fees), AI Insights (top priority list).

## 5. Use your own data

*Data & API → Upload CSVs*, then **Reconcile uploaded CSVs**. Required columns:

- Gateway: `transaction_id, order_id, merchant_id, amount, payment_method, status, refund_amount, fee, tax, settlement_id, settlement_date, transaction_time`
- Bank: `bank_txn_id, date, description, credit, debit, reference`
- Accounting: `journal_id, invoice_id, date, amount, type` (`CREDIT` = sale, `DEBIT` = refund)

## 6. Turn on LLM wording (optional)

Set `LLM_API_KEY` (plus `LLM_BASE_URL` / `LLM_MODEL` for Groq, Gemini or another OpenAI-compatible provider, see `.env.example`). Then **Explain with AI** in an exception and the assistant's policy answers use the model. The model receives only figures the engine already calculated and is told not to recompute them. Never commit your `.env`.

## API quick reference

`GET /api/summary` · `GET /api/trend` · `GET /api/exceptions` · `GET /api/exceptions/{id}` · `POST /api/exceptions/{id}/resolve` · `GET /api/merchants` · `GET /api/settlements` · `POST /api/assistant` · `POST /api/pipeline/run?source=synthetic|csv` · `POST /api/upload/{gateway|bank|accounting}` · `GET /api/export/{table}.csv`

## Known limits

- No authentication (the original brief listed JWT). Add it before exposing the app beyond a trusted network.
- The anomaly model is an unsupervised Isolation Forest only (no Random Forest/XGBoost, since there are no labelled outcomes to train on).
- The assistant maps questions to fixed, safe SQL templates rather than generating free-form SQL.
- Reconciliation runs at settlement level (one bank credit covers many payments); there is no one-bank-row-per-payment mode.
- Fee rates, T+1 cycle and policy documents in `docs/kb/` are illustrative, not Razorpay's real terms.
- Tested end-to-end on SQLite. The PostgreSQL and Docker paths are configured but were not executed in the build environment.
