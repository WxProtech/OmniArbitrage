"""Configuration loading and validation."""

import os
from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, Field


class GeneralConfig(BaseModel):
    """General configuration."""
    log_level: str = "INFO"
    dry_run: bool = True


class PlatformConfig(BaseModel):
    """Configuration for a single platform."""
    enabled: bool = False
    api_url: str = ""
    chain_id: Optional[int] = None
    
    # Direct values (recommended for local configs outside repo)
    private_key_value: Optional[str] = None
    api_key_value: Optional[str] = None
    api_secret_value: Optional[str] = None
    api_passphrase_value: Optional[str] = None
    
    # Funder address (proxy wallet) - required for Magic/Email login users
    # This is the Polymarket proxy wallet address where your USDC is held
    # Find it at: polymarket.com -> Settings -> Wallet Address
    funder_address: Optional[str] = None
    
    # Environment variable references (for CI/CD or shared configs)
    private_key_env: str = ""
    api_key_env: str = ""
    api_secret_env: str = ""
    api_passphrase_env: str = ""
    
    @property
    def private_key(self) -> Optional[str]:
        """Get private key - direct value takes priority over env var."""
        if self.private_key_value:
            return self.private_key_value
        if self.private_key_env:
            return os.getenv(self.private_key_env)
        return None
    
    @property
    def api_key(self) -> Optional[str]:
        """Get API key - direct value takes priority over env var."""
        if self.api_key_value:
            return self.api_key_value
        if self.api_key_env:
            return os.getenv(self.api_key_env)
        return None
    
    @property
    def api_secret(self) -> Optional[str]:
        """Get API secret - direct value takes priority over env var."""
        if self.api_secret_value:
            return self.api_secret_value
        if self.api_secret_env:
            return os.getenv(self.api_secret_env)
        return None
    
    @property
    def api_passphrase(self) -> Optional[str]:
        """Get API passphrase - direct value takes priority over env var."""
        if self.api_passphrase_value:
            return self.api_passphrase_value
        if self.api_passphrase_env:
            return os.getenv(self.api_passphrase_env)
        return None
    
    def has_api_credentials(self) -> bool:
        """Check if direct API credentials are configured."""
        return bool(self.api_key and self.api_secret and self.api_passphrase)


class PlatformsConfig(BaseModel):
    """Configuration for all platforms."""
    polymarket: PlatformConfig = Field(default_factory=PlatformConfig)
    opinion: PlatformConfig = Field(default_factory=PlatformConfig)


class ArbitrageConfig(BaseModel):
    """Arbitrage detection configuration."""
    min_spread_bps: int = 50  # basis points
    min_profit_usd: float = 5.0
    max_position_usd: float = 1000.0
    slippage_tolerance: float = 0.01
    scan_interval_seconds: int = 5


class RiskConfig(BaseModel):
    """Risk management configuration."""
    max_total_exposure_usd: float = 10000.0
    max_per_market_usd: float = 2000.0
    max_per_platform_usd: float = 5000.0
    circuit_breaker_loss_usd: float = 500.0
    circuit_breaker_cooldown: int = 3600  # seconds


class DatabaseConfig(BaseModel):
    """Database configuration."""
    url_env: str = "DATABASE_URL"
    
    @property
    def url(self) -> Optional[str]:
        """Get database URL from environment variable."""
        return os.getenv(self.url_env)


class RedisConfig(BaseModel):
    """Redis configuration."""
    url: str = "redis://localhost:6379/0"



class ApiConfig(BaseModel):
    """API server configuration."""
    host: str = "0.0.0.0"
    port: int = 8080
    enabled: bool = True


class NotificationConfig(BaseModel):
    """Notification configuration."""
    enabled: bool = True
    feishu_webhook: Optional[str] = None



class TradingConfig(BaseModel):
    """Trading execution configuration."""
    mode: str = "mock"             # "mock" = 模拟交易, "real" = 实盘交易
    mock_slippage_bps: int = 10    # 模拟滑点 (基点, 10 = 0.1%)
    mock_commission_bps: int = 5   # 模拟手续费 (基点, 5 = 0.05%)
    db_path: str = "data/trading.db"  # SQLite 数据库路径
    default_initial_balance: float = 1000.0  # 新账户默认初始资金 (USDC)



class Config(BaseModel):
    """Main configuration class."""
    general: GeneralConfig = Field(default_factory=GeneralConfig)
    platforms: PlatformsConfig = Field(default_factory=PlatformsConfig)
    arbitrage: ArbitrageConfig = Field(default_factory=ArbitrageConfig)
    risk: RiskConfig = Field(default_factory=RiskConfig)
    trading: TradingConfig = Field(default_factory=TradingConfig)
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    redis: RedisConfig = Field(default_factory=RedisConfig)
    api: ApiConfig = Field(default_factory=ApiConfig)
    notifications: NotificationConfig = Field(default_factory=NotificationConfig)


def get_config_search_paths() -> list[Path]:
    """
    Get list of paths to search for config file, in priority order.
    
    Priority:
    1. OMNI_ARB_CONFIG environment variable
    2. ~/.omni_arb/config.yaml (safest - outside repo)
    3. ./config/config.yaml (project local)
    4. ./config/config.example.yaml (fallback template)
    """
    paths = []
    
    # 1. Environment variable
    env_config = os.getenv("OMNI_ARB_CONFIG")
    if env_config:
        paths.append(Path(env_config))
    
    # 2. User home directory (safest location - outside git repo)
    home_config = Path.home() / ".omni_arb" / "config.yaml"
    paths.append(home_config)
    
    # 3. Project local config
    paths.append(Path("config/config.yaml"))
    
    # 4. Example config as fallback
    paths.append(Path("config/config.example.yaml"))
    
    return paths


def load_config(config_path: Optional[str] = None) -> Config:
    """
    Load configuration from YAML file.
    
    Search order (first found wins):
    1. Explicit config_path argument
    2. OMNI_ARB_CONFIG environment variable
    3. ~/.omni_arb/config.yaml (recommended for secrets!)
    4. ./config/config.yaml
    5. ./config/config.example.yaml
    
    Args:
        config_path: Optional explicit path to configuration file.
        
    Returns:
        Loaded and validated Config object.
    """
    # If explicit path provided, use it
    if config_path:
        path = Path(config_path)
        if path.exists():
            return _load_from_path(path)
    
    # Search through priority paths
    for path in get_config_search_paths():
        if path.exists():
            # Log which config is being used (helpful for debugging)
            print(f"📁 Loading config from: {path}")
            return _load_from_path(path)
    
    # No config found, return defaults
    print("⚠️  No config file found, using defaults (dry_run=True)")
    return Config()


def _load_from_path(path: Path) -> Config:
    """Load config from a specific path."""
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return Config(**data) if data else Config()
