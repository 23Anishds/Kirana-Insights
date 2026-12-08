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
URGENT_PROB_THRESHOLD = 0.60
SOON_PROB_THRESHOLD = 0.30
LEAD_DAYS_DEFAULT = 2
LEAD_DAYS_SOON_WINDOW = 3  # days_left <= lead_days + 3 triggers 'soon'
SAFETY_STOCK_Z = 1.65      # 95% service level factor

# Validation residuals (computed on validation split: 10th and 90th percentiles)
RESIDUAL_Q10 = -4.13
RESIDUAL_Q90 = 4.63

# Undo window in seconds
ORDER_UNDO_WINDOW_SECONDS = 60
