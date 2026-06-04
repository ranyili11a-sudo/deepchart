"""LLM client for DeepChart — uses config module for settings."""

from config import config


def get_llm_client():
    """Create an LLM client from global config."""
    return {
        "model": config.llm_model,
        "api_key": config.llm_api_key,
        "base_url": config.llm_base_url,
    }


def generate_chart_description(data_summary: str, chart_type: str = "bar") -> dict:
    """Generate a chart description from a data summary.

    Args:
        data_summary: Text summary of the data to visualize.
        chart_type: Type of chart (bar, line, pie, scatter).

    Returns:
        Dict with chart description ready for frontend rendering.
    """
    client = get_llm_client()
    return {
        "client": client["model"],
        "type": chart_type,
        "prompt": f"Generate an ECharts option for: {data_summary}",
        "width": config.default_width,
        "height": config.default_height,
        "theme": config.default_theme,
    }
