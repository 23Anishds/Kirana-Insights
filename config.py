"""Configuration for Kirana Insight application.
"""
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Auto-load .env file if present
env_file = os.path.join(BASE_DIR, ".env")
if os.path.exists(env_file):
    try:
        with open(env_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip().strip("'\"")
                    if k not in os.environ:
                        os.environ[k] = v
    except Exception:
        pass

STORE_ID = os.environ.get("STORE_ID", "S001")
STORE_NAME = os.environ.get("STORE_NAME", "Kirana Insight")

# KIRANA_DB_PATH lets tests / alternate deployments point at a different SQLite file.
DB_PATH = os.environ.get("KIRANA_DB_PATH") or os.path.join(BASE_DIR, "app.db")

# Database Backend Configuration (PostgreSQL / SQLite)
# Set DATABASE_URL to a valid PostgreSQL connection string, e.g.:
# postgresql://postgres:password@localhost:5432/kirana_db
# Or from cloud providers (Neon, Supabase, AWS RDS, Render, etc.)
DATABASE_URL = os.environ.get("DATABASE_URL", "")

# Fallback to individual env vars if DATABASE_URL is not set directly
if not DATABASE_URL and os.environ.get("POSTGRES_DB"):
    pg_user = os.environ.get("POSTGRES_USER", "postgres")
    pg_pass = os.environ.get("POSTGRES_PASSWORD", "")
    pg_host = os.environ.get("POSTGRES_HOST", "localhost")
    pg_port = os.environ.get("POSTGRES_PORT", "5432")
    pg_db = os.environ.get("POSTGRES_DB", "kirana_db")
    DATABASE_URL = f"postgresql://{pg_user}:{pg_pass}@{pg_host}:{pg_port}/{pg_db}"

DB_ENGINE = "postgresql" if (DATABASE_URL and "postgres" in DATABASE_URL.lower()) else "sqlite"

ARTIFACTS_DIR = os.path.join(BASE_DIR, "artifacts")
MODELS_PATH = os.path.join(ARTIFACTS_DIR, "models.joblib")
LATEST_FEATURES_CSV = os.path.join(ARTIFACTS_DIR, "s001_latest_features.csv")
HISTORY_CSV = os.path.join(ARTIFACTS_DIR, "s001_history.csv")

# Thresholds for ML Risk Prediction
URGENT_PROB_THRESHOLD = float(os.environ.get("KIRANA_URGENT_PROB_THRESHOLD", "0.60"))
SOON_PROB_THRESHOLD = float(os.environ.get("KIRANA_SOON_PROB_THRESHOLD", "0.30"))
LEAD_DAYS_DEFAULT = int(os.environ.get("KIRANA_DEFAULT_LEAD_DAYS", "2"))
LEAD_DAYS_SOON_WINDOW = 3  # days_left <= lead_days + 3 triggers 'soon'
SAFETY_STOCK_Z = float(os.environ.get("KIRANA_SAFETY_STOCK_Z", "1.65"))      # 95% service level factor
# Fallbacks used when supplier lead time / safety stock history is unavailable.
DEFAULT_LEAD_DAYS = max(1, LEAD_DAYS_DEFAULT)
DEFAULT_SAFETY_STOCK = float(os.environ.get("KIRANA_DEFAULT_SAFETY_STOCK", "5.0"))
MIN_HISTORY_DAYS = int(os.environ.get("KIRANA_MIN_HISTORY_DAYS", "1"))

# Validation residuals (computed on validation split: 10th and 90th percentiles)
RESIDUAL_Q10 = -4.13
RESIDUAL_Q90 = 4.63

# Undo window in seconds
ORDER_UNDO_WINDOW_SECONDS = 60

# Customer Demand Intelligence (local Sentence-BERT + clustering)
DEMAND_MODEL_NAME = os.environ.get("KIRANA_DEMAND_MODEL", "all-MiniLM-L6-v2")
# Optional project-local model cache directory. When empty, the default
# sentence-transformers / Hugging Face local cache is used.
DEMAND_MODEL_CACHE_DIR = os.environ.get("KIRANA_DEMAND_MODEL_CACHE_DIR") or None
DEMAND_ALLOW_MODEL_DOWNLOAD = os.environ.get("KIRANA_ALLOW_MODEL_DOWNLOAD", "1").lower() not in ("0", "false", "no")
DEMAND_GROUP_SIM_THRESHOLD = float(os.environ.get("KIRANA_DEMAND_GROUP_SIM_THRESHOLD", "0.72"))
DEMAND_MATCH_THRESHOLD = float(os.environ.get("KIRANA_DEMAND_MATCH_THRESHOLD", "0.70"))
DEMAND_TREND_DAYS = max(2, int(os.environ.get("KIRANA_DEMAND_TREND_DAYS", "14")))

# AI Store Assistant (local Ollama only, never called from the browser directly)
OLLAMA_CHAT_URL = os.environ.get(
    "KIRANA_OLLAMA_URL",
    os.environ.get("OLLAMA_URL", "http://localhost:11434/api/chat"),
)
OLLAMA_MODEL = os.environ.get("KIRANA_OLLAMA_MODEL", "qwen3.5:4b")
OLLAMA_TIMEOUT_SECONDS = max(5.0, float(os.environ.get("KIRANA_OLLAMA_TIMEOUT", "120")))
OLLAMA_CONNECT_TIMEOUT_SECONDS = max(1.0, float(os.environ.get("KIRANA_OLLAMA_CONNECT_TIMEOUT", "3")))
ASSISTANT_MAX_TOOL_ROUNDS = max(1, int(os.environ.get("KIRANA_ASSISTANT_MAX_TOOL_ROUNDS", "4")))
ASSISTANT_HISTORY_LIMIT = max(0, int(os.environ.get("KIRANA_ASSISTANT_HISTORY_LIMIT", "10")))
