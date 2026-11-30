"""Central configuration. Everything can be overridden with environment variables."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("DATA_DIR", BASE_DIR / "data"))
MODEL_DIR = Path(os.getenv("MODEL_DIR", BASE_DIR / "models"))
KB_DIR = BASE_DIR / "docs" / "kb"
DATA_DIR.mkdir(parents=True, exist_ok=True)
MODEL_DIR.mkdir(parents=True, exist_ok=True)

# SQLite by default (zero setup). For PostgreSQL use:
# postgresql+psycopg2://user:password@host:5432/dbname
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{DATA_DIR / 'settlesense.db'}")

# Differences up to this many rupees are treated as rounding, not exceptions.
AMOUNT_TOLERANCE = float(os.getenv("AMOUNT_TOLERANCE", "1.0"))
# A bank credit later than expected date + this many days is a delayed settlement.
SLA_GRACE_DAYS = int(os.getenv("SLA_GRACE_DAYS", "1"))

# Optional LLM (any OpenAI-compatible API: OpenAI, Groq, Gemini's OpenAI endpoint, Ollama...).
# Without a key the app still works using deterministic explanations.
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")
