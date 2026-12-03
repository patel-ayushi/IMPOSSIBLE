"""Optional LLM reasoning adapter (Anthropic Claude).

Enabled only when ``ANTHROPIC_API_KEY`` (or another credential the Anthropic
SDK resolves) is present AND the run is started in ``llm`` mode.

The LLM never touches state directly. It may only:
  * choose which of the agent's *pre-enumerated, graph-derived* candidate
    concessions to offer (by id) and explain why, and
  * phrase a summary of the deterministic, graph-backed explanation.

Every choice is validated: ids outside the candidate list are rejected, the
count is capped, and any failure (no key, network, refusal, schema error)
falls back to the deterministic policy for that agent and is reported as such.
Secrets are never placed into prompts.
"""

from __future__ import annotations

import json
import logging
import os

from pydantic import BaseModel, Field

log = logging.getLogger("impossible.llm")

DEFAULT_MODEL = "claude-opus-5-5"


class ConcessionChoice(BaseModel):
    option_ids: list[str] = Field(description="ids chosen from the candidate list, most preferred first")
    rationale: str = Field(description="one or two sentences, in the agent's voice, grounded in the given facts")


class ExplanationSummary(BaseModel):
    headline: str
    summary: str


class LLMAdapter:
    def __init__(self) -> None:
        self.model = os.environ.get("IMPOSSIBLE_LLM_MODEL", DEFAULT_MODEL)
        self.max_tokens = int(os.environ.get("IMPOSSIBLE_LLM_MAX_TOKENS", "2000"))
        self._client = None
        self.calls = 0
        self.failures = 0
        self.max_calls_per_run = int(os.environ.get("IMPOSSIBLE_LLM_MAX_CALLS", "40"))

    @staticmethod
    def configured() -> bool:
        return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))

    def _get(self):
        if self._client is None:
            import anthropic
            self._client = anthropic.Anthropic(timeout=30.0, max_retries=1)
        return self._client

    def choose_concessions(self, agent: dict, view: dict, situation: str, candidates: list[dict],
                           k: int) -> tuple[list[str], str] | None:
        """Return (validated ids, rationale) or None to signal policy fallback."""
        if not self.configured() or self.calls >= self.max_calls_per_run:
            return None
        self.calls += 1
        allowed = {c["id"] for c in candidates}
        prompt = (
            f"You are {agent['name']}, the {agent['role']} agent in a multi-agent operations negotiation.\n"
            f"Your objective: {agent['objective']}.\n\n"
            f"Your bounded view of the world (JSON):\n{json.dumps(view, default=str)[:6000]}\n\n"
            f"Situation discovered in the shared commitment graph:\n{situation[:3000]}\n\n"
            f"You must offer at most {k} concessions. Choose ONLY from these candidate ids (JSON):\n"
            f"{json.dumps(candidates, default=str)[:6000]}\n\n"
            "Prefer concessions that resolve the blocking constraints at the lowest cost to your own objective. "
            "A deterministic validator and solver will check everything you offer; invalid offers are rejected. "
            "Do not invent ids, quantities or facts."
        )
        try:
            resp = self._get().messages.parse(
                model=self.model,
                max_tokens=self.max_tokens,
                output_config={"effort": "low"},
                messages=[{"role": "user", "content": prompt}],
                output_format=ConcessionChoice,
            )
            if getattr(resp, "stop_reason", None) == "refusal" or resp.parsed_output is None:
                self.failures += 1
                return None
            choice: ConcessionChoice = resp.parsed_output
            ids = [i for i in choice.option_ids if i in allowed][:k]
            if not ids:
                self.failures += 1
                return None
            return ids, choice.rationale[:600]
        except Exception as e:  # network, auth, schema - fall back deterministically
            self.failures += 1
            log.warning("LLM concession call failed: %s", type(e).__name__)
            return None

    def summarize(self, evidence: dict) -> ExplanationSummary | None:
        if not self.configured() or self.calls >= self.max_calls_per_run:
            return None
        self.calls += 1
        prompt = (
            "Summarize this verified negotiation outcome for an operations executive in at most 90 words. "
            "Use ONLY facts present in the JSON evidence; do not add numbers that are not there.\n\n"
            + json.dumps(evidence, default=str)[:12000]
        )
        try:
            resp = self._get().messages.parse(
                model=self.model, max_tokens=self.max_tokens, output_config={"effort": "low"},
                messages=[{"role": "user", "content": prompt}], output_format=ExplanationSummary)
            if getattr(resp, "stop_reason", None) == "refusal":
                return None
            return resp.parsed_output
        except Exception as e:
            self.failures += 1
            log.warning("LLM summary call failed: %s", type(e).__name__)
            return None
