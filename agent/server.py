"""MCP server with the three read-only tools (ADR 0017).

    pip install -e ".[agent]"
    SUPABASE_URL=https://urfygzyojmdrohqulvod.supabase.co SUPABASE_ANON_KEY=<public key> \
        python -m agent.server

Any MCP client can then ask about food prices; it can only read the certified metrics.
"""

from __future__ import annotations

import os

from agent.tools import RestSource, ToolError, Tools

INSTRUCTIONS = (
    "Answer questions about how farm-gate price changes reach consumer food prices in Europe, "
    "using only these tools. Always state the country, the year and the unit. If no metric "
    "answers the question, say you do not know; never compute a formula of your own. "
    "Averages across countries only through the aggregate tool. If the question does not say "
    "which country or which period, ask the user before giving any number."
)


def build(tools: Tools):
    from mcp.server.mcpserver import MCPServer

    server = MCPServer("food-prices", instructions=INSTRUCTIONS)

    def safe(fn, *args, **kwargs) -> dict:
        try:
            return fn(*args, **kwargs)
        except ToolError as exc:
            return {"error": str(exc)}

    @server.tool()
    def list_metrics() -> dict:
        """List the published metrics: name, unit, meaning and whether each is certified."""
        return safe(tools.list_metrics)

    @server.tool()
    def get_metric(
        metric: str, countries: list[str] | None = None, years: list[int] | None = None
    ) -> dict:
        """Values of one metric per country (ISO3, e.g. ESP) and year. Leave a filter empty for all."""
        return safe(tools.get_metric, metric, countries, years)

    @server.tool()
    def compare_countries(
        metric: str, year: int, top: int = 10, highest_first: bool = True
    ) -> dict:
        """Rank countries by one metric in one year."""
        return safe(tools.compare_countries, metric, year, top, highest_first)

    @server.tool()
    def aggregate(metric: str, year: int, countries: list[str] | None = None) -> dict:
        """Unweighted mean across countries, only where the catalogue allows one."""
        return safe(tools.aggregate, metric, year, countries)

    return server


def main() -> None:
    url, key = os.environ["SUPABASE_URL"], os.environ["SUPABASE_ANON_KEY"]
    build(Tools(RestSource(url, key))).run()


if __name__ == "__main__":
    main()
