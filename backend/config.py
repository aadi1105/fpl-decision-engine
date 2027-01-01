import os
from typing import Optional
try:
    from pydantic_settings import BaseSettings
except ImportError:
    BaseSettings = object


def is_demo_mode_enabled() -> bool:
    """Return True only when explicit demo mode (synthetic or public_snapshot) is enabled via FPL_DEMO_MODE."""
    return os.getenv("FPL_DEMO_MODE", "").strip().lower() in ("1", "true", "yes")


def get_demo_kind() -> str:
    """Return 'public_snapshot' when serving a local public-data snapshot, else 'synthetic'."""
    raw = os.getenv("FPL_DEMO_KIND", "").strip().lower()
    if raw in ("public_snapshot", "public-snapshot", "public"):
        return "public_snapshot"
    return "synthetic"


def _load_dotenv_if_present() -> None:
    """Load key=value pairs from a local .env file without overriding existing environment variables.
    Intentionally skipped in explicit demo mode so personal .env settings never leak into the demo."""
    if is_demo_mode_enabled():
        return
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env_path = os.path.join(project_root, ".env")
    if not os.path.exists(env_path):
        return
    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = val
    except Exception:
        pass


_load_dotenv_if_present()


def _resolve_initial_database_url() -> str:
    default_prod_url = f"sqlite:///{os.path.join(os.path.dirname(os.path.dirname(__file__)), 'fpl_engine.db')}"
    if is_demo_mode_enabled():
        from backend.demo import (
            assert_safe_demo_db_path,
            assert_safe_demo_entry_id,
            assert_safe_public_snapshot_db_path,
            build_demo_database_url,
            build_public_snapshot_database_url,
            resolve_demo_db_path,
            resolve_public_snapshot_db_path,
        )
        demo_kind = get_demo_kind()
        raw_entry = os.getenv("FPL_ENTRY_ID")
        if demo_kind == "public_snapshot":
            if raw_entry is not None and raw_entry.strip():
                raise RuntimeError(
                    f"DEMO SAFETY VIOLATION: public-snapshot demo mode forbids FPL_ENTRY_ID (got {raw_entry!r})."
                )
            raw_db_url = os.getenv("DATABASE_URL")
            if raw_db_url and raw_db_url.strip():
                assert_safe_public_snapshot_db_path(raw_db_url.strip())
                return raw_db_url.strip()
            return build_public_snapshot_database_url(resolve_public_snapshot_db_path())

        if raw_entry is not None and raw_entry.strip():
            assert_safe_demo_entry_id(raw_entry.strip())
        else:
            os.environ["FPL_ENTRY_ID"] = str(assert_safe_demo_entry_id(None))

        raw_db_url = os.getenv("DATABASE_URL")
        if raw_db_url and raw_db_url.strip():
            assert_safe_demo_db_path(raw_db_url.strip())
            return raw_db_url.strip()
        return build_demo_database_url(resolve_demo_db_path())
    return os.getenv("DATABASE_URL", default_prod_url)


class Settings:
    PROJECT_NAME: str = "FPL 2026/27 Decision Engine"
    API_V1_STR: str = "/api/v1"
    MODEL_VERSION: str = "Hybrid Statistical + ML Engine v1.0"

    # FPL API Base URL
    FPL_API_BASE_URL: str = os.getenv("FPL_API_BASE_URL", "https://fantasy.premierleague.com/api")

    @staticmethod
    def get_configured_fpl_entry_id(require: bool = False) -> Optional[int]:
        """
        Resolve explicitly configured FPL_ENTRY_ID from the environment.
        Never falls back to a hardcoded personal manager ID.
        When require=True, raises a clear ValueError if missing or invalid.
        """
        raw_val = os.getenv("FPL_ENTRY_ID")
        if raw_val is None or not raw_val.strip():
            if require:
                raise ValueError(
                    "Missing required configuration: FPL_ENTRY_ID is not set. "
                    "Set FPL_ENTRY_ID=<your_fpl_entry_id> in your .env file or environment "
                    "(see .env.example), or pass fpl_entry_id explicitly."
                )
            return None

        cleaned = raw_val.strip()
        if not (cleaned.isdigit() and int(cleaned) > 0):
            if require:
                raise ValueError(
                    f"Invalid configuration for FPL_ENTRY_ID ('{cleaned}'). "
                    "FPL_ENTRY_ID must be a positive integer FPL manager entry ID (see .env.example)."
                )
            return None
        return int(cleaned)

    def require_fpl_entry_id(self, explicit_entry_id: Optional[int] = None) -> int:
        """
        Return explicit_entry_id if provided, otherwise require FPL_ENTRY_ID from configuration.
        Raises a clear, actionable ValueError if neither is configured or valid.
        """
        if explicit_entry_id is not None:
            try:
                parsed = int(explicit_entry_id)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"Invalid fpl_entry_id ('{explicit_entry_id}'). Must be a positive integer."
                ) from exc
            if parsed <= 0:
                raise ValueError(
                    f"Invalid fpl_entry_id ('{explicit_entry_id}'). Must be a positive integer."
                )
            return parsed
        res = self.get_configured_fpl_entry_id(require=True)
        assert res is not None
        return res

    @property
    def FPL_ENTRY_ID(self) -> Optional[int]:
        return self.get_configured_fpl_entry_id(require=False)

    @property
    def DEFAULT_FPL_ENTRY_ID(self) -> Optional[int]:
        return self.get_configured_fpl_entry_id(require=False)

    @property
    def DEMO_MODE(self) -> bool:
        return is_demo_mode_enabled()

    @property
    def ENABLE_OFFLINE_PRICE_FALLBACK(self) -> bool:
        if self.DEMO_MODE:
            return True
        return os.getenv("ENABLE_OFFLINE_PRICE_FALLBACK", "false").strip().lower() in ("1", "true", "yes")

    # Database Settings
    DATABASE_URL: str = _resolve_initial_database_url()

    # Model Weights for Ensemble
    WEIGHT_INTERNAL: float = 0.40
    WEIGHT_FPL_REVIEW: float = 0.30
    WEIGHT_FFS: float = 0.20
    WEIGHT_FFFIX: float = 0.10

    # Default Optimization Horizon Weights (Current GW + 3)
    # GW0: 55%, GW1: 20%, GW2: 15%, GW3: 10%
    DEFAULT_HORIZON_WEIGHTS: list = [0.55, 0.20, 0.15, 0.10]

    # 2026/27 FPL Rules Configuration
    DEFCON_DEFENDER_THRESHOLD: int = 10  # CBIT threshold for 2pts in 2026/27
    DEFCON_POINTS: int = 2
    DEFCON_MAX_POINTS: int = 2

    # Default Budget & Squad Constraints
    TOTAL_BUDGET: int = 1000  # £100.0m represented in tenths
    MAX_PLAYERS_PER_TEAM: int = 3
    SQUAD_SIZE: int = 15

    POSITION_COUNTS = {
        "GKP": 2,
        "DEF": 5,
        "MID": 5,
        "FWD": 3
    }

    STARTING_FORMATION_LIMITS = {
        "GKP": (1, 1),
        "DEF": (3, 5),
        "MID": (2, 5),
        "FWD": (1, 3)
    }

settings = Settings()
