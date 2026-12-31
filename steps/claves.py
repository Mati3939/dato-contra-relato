"""API keys for one analysis.

Keys come from the environment (local use) or from the person's own browser
(cloud use). They travel as an argument, never through os.environ, so two
analyses running at once cannot mix them, and repr() never prints them.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Claves:
    gemini: str = field(default="", repr=False)
    tavily: str = field(default="", repr=False)
    factcheck: str = field(default="", repr=False)

    @classmethod
    def desde_entorno(cls) -> "Claves":
        return cls(
            gemini=os.environ.get("GEMINI_API_KEY", "").strip(),
            tavily=os.environ.get("TAVILY_API_KEY", "").strip(),
            factcheck=os.environ.get("FACTCHECK_API_KEY", "").strip(),
        )

    def completar_con(self, otras: "Claves") -> "Claves":
        """Own values first, `otras` for whatever is missing."""
        return Claves(
            gemini=self.gemini or otras.gemini,
            tavily=self.tavily or otras.tavily,
            factcheck=self.factcheck or otras.factcheck,
        )
