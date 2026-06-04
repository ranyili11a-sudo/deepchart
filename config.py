"""DeepChart configuration module."""

import os
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class ChartConfig:
    """Core chart configuration."""

    # LLM settings
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", "gpt-4o"))
    llm_api_key: str = field(default_factory=lambda: os.getenv("LLM_API_KEY", ""))
    llm_base_url: str = field(default_factory=lambda: os.getenv("LLM_BASE_URL", "https://api.openai.com/v1"))

    # Chart settings
    default_width: int = 800
    default_height: int = 600
    default_theme: str = "light"

    # Sandbox settings
    sandbox_timeout: int = 30
    max_csv_size_mb: int = 10

    @classmethod
    def from_env(cls) -> "ChartConfig":
        """Load configuration from environment variables."""
        return cls()


# Global config instance
config = ChartConfig.from_env()
