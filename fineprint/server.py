"""FastMCP stdio server exposing Fine Print's 7 procurement specialists + describe_suite."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

try:
    from mcp.server.fastmcp import FastMCP
except ModuleNotFoundError:  # mcp >= 2.0 renamed FastMCP -> MCPServer
    from mcp.server.mcpserver import MCPServer as FastMCP

from fineprint.exposure import price_exposure as _price_exposure
from fineprint.extract import extract_terms as _extract_terms
from fineprint.lead_time import forecast_lead_time as _forecast_lead_time
from fineprint.level import level_commercial as _level_commercial
from fineprint.llm import DEFAULT_PRICING_PER_1M, MODEL_PRICING_PER_1M, get_model_name, repo_root
from fineprint.pipeline import review_package as _review_package
from fineprint.schema import (
    CLAUSE_TYPES,
    CRITICAL_CLAUSE_TYPES,
    SCOPE_CATEGORIES,
    BidExposure,
    BidScope,
    BidTerms,
    LeadTimeForecast,
)
from fineprint.scope import extract_scope as _extract_scope
from fineprint.scope import level_scope as _level_scope

mcp = FastMCP(
    name="fineprint",
    instructions=(
        "Fine Print procurement commercial-terms specialist suite. "
        "Extracts verified commercial clauses from supplier quotes, forecasts realistic lead times, "
        "prices P10/P50/P90 risk exposures deterministically, and levels bids into award/hold recommendations."
    ),
)


def _resolve_allowed_path(raw_path: str, *, allow_missing: bool = False) -> Path:
    """Restrict filesystem paths to the repository's data/ and out/ directories."""
    root = repo_root().resolve()
    allowed_roots = ((root / "data").resolve(), (root / "out").resolve())

    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = root / candidate
    resolved = candidate.resolve()

    if not any(resolved == base or resolved.is_relative_to(base) for base in allowed_roots):
        raise ValueError(
            f"Access denied: path '{raw_path}' must reside inside the repository's data/ or out/ directory."
        )
    if not allow_missing and not resolved.exists():
        raise FileNotFoundError(f"Path not found: {resolved}")
    return resolved


@mcp.tool()
def describe_suite() -> dict[str, Any]:
    """Describe the Fine Print MCP specialist suite, shared schema, clause taxonomy, and workflow."""
    return {
        "name": "Fine Print",
        "version": "0.1.0",
        "summary": (
            "Procurement commercial-terms specialist suite that turns supplier quotes into "
            "verified clause matrices, realistic lead-time ranges, deterministic P10/P50/P90 dollar "
            "exposures, risk-adjusted bid rankings, and draft clarification emails."
        ),
        "tools": [
            {
                "name": "extract_terms",
                "role": "Reads one quote document (PDF/TXT/MD) and returns 13 verified typed clauses.",
                "output_schema": "BidTerms",
            },
            {
                "name": "forecast_lead_time",
                "role": "Forecasts P10/P50/P90 lead time in weeks and ship dates via split-conformal history.",
                "output_schema": "LeadTimeForecast",
            },
            {
                "name": "price_exposure",
                "role": "Runs seeded Monte Carlo (N=4000) pricing per clause with document/assumption/forecast labels.",
                "output_schema": "BidExposure",
            },
            {
                "name": "level_commercial",
                "role": "Ranks bids by adjusted P50, decides award vs hold, and drafts clarification questions.",
                "output_schema": "LevelResult",
            },
            {
                "name": "extract_scope",
                "role": "Extracts verified scope inclusions, exclusions, by-others items, allowances, options, and itemized prices from one quote.",
                "output_schema": "BidScope",
            },
            {
                "name": "level_scope",
                "role": "Aligns bid scopes onto one matrix, prices non-overlapping gaps from peer itemized prices, and drafts scope clarifications.",
                "output_schema": "ScopeLevel",
            },
            {
                "name": "review_package",
                "role": "Runs terms extraction, scope extraction & leveling, lead-time forecasting, exposure pricing, and commercial leveling on a package folder and writes review.json + report.html.",
                "output_schema": "PackageReview",
            },
            {
                "name": "describe_suite",
                "role": "Returns metadata about this specialist suite and its shared contract.",
                "output_schema": "dict",
            },
        ],
        "clause_types": list(CLAUSE_TYPES),
        "critical_clause_types": sorted(CRITICAL_CLAUSE_TYPES),
        "scope_categories": list(SCOPE_CATEGORIES),
        "trust_rules": [
            "Every present/ambiguous clause quote is verified against source document text via locate().",
            "Every numeric parameter must appear in its own verified quote via number_supported().",
            "All dollar exposure math is deterministic seeded Monte Carlo in Python (never LLM math).",
            "Silent critical clauses are marked unpriced ($0) and trigger human review / HOLD.",
            "Clarification emails are deterministic drafts only and are never sent automatically.",
        ],
        "allowed_path_roots": ["data/", "out/"],
        "model": {
            "name": get_model_name(None),
            "provider": "OpenAI-compatible chat completions with strict JSON schema "
            "(set FINEPRINT_MODEL / OPENAI_BASE_URL to change)",
            "price_per_1m_tokens_usd": dict(zip(("input", "output"), MODEL_PRICING_PER_1M.get(
                get_model_name(None), DEFAULT_PRICING_PER_1M))),
            "calls": "two per quote (terms and scope), all in parallel; everything after extraction is local Python",
        },
        "measured": {
            "cost_per_quote_usd": "about 0.046 with gpt-6.2-sol (terms 0.023 + scope 0.023)",
            "switchgear_4_bids": {"cost_usd": 0.18, "wall_time_s": 25},
            "chillers_3_bids": {"cost_usd": 0.12, "wall_time_s": 22},
            "cache_replay_wall_time_s": "under 0.3",
            "source": "out/*/review.json run blocks, docs/EVAL.md",
        },
    }


@mcp.tool()
def extract_terms(doc_path: str, bid_id: str | None = None, offline: bool = False) -> dict[str, Any]:
    """Extract and verify 13 commercial clauses from one quote document in data/ or out/."""
    resolved = _resolve_allowed_path(doc_path)
    result = _extract_terms(resolved, bid_id=bid_id, offline=offline)
    return result.model_dump(mode="json")


@mcp.tool()
def forecast_lead_time(
    equipment_class: str,
    quoted_weeks_min: int | None = None,
    quoted_weeks_max: int | None = None,
    award_date: str | None = None,
    basis: str | None = None,
) -> dict[str, Any]:
    """Forecast P10/P50/P90 lead time (weeks) and ship dates for an equipment class."""
    quoted: list[int] | None = None
    if quoted_weeks_min is not None and quoted_weeks_max is not None:
        quoted = [quoted_weeks_min, quoted_weeks_max]
    elif quoted_weeks_min is not None:
        quoted = [quoted_weeks_min, quoted_weeks_min]
    elif quoted_weeks_max is not None:
        quoted = [quoted_weeks_max, quoted_weeks_max]

    result = _forecast_lead_time(
        equipment_class=equipment_class,
        quoted_weeks=quoted,
        award_date=award_date,
        basis=basis,
    )
    return result.model_dump(mode="json")


@mcp.tool()
def price_exposure(
    bid_terms_json: str,
    context_json: str,
    lead_time_json: str | None = None,
) -> dict[str, Any]:
    """Price P10/P50/P90 commercial risk exposures for a single bid from JSON inputs."""
    bid_terms = BidTerms.model_validate_json(bid_terms_json)
    context = json.loads(context_json)
    lead_time = LeadTimeForecast.model_validate_json(lead_time_json) if lead_time_json else None
    result = _price_exposure(bid_terms, context, lead_time)
    return result.model_dump(mode="json")


@mcp.tool()
def level_commercial(
    exposures_json: str,
    bids_json: str,
    context_json: str,
) -> dict[str, Any]:
    """Rank bids by risk-adjusted P50, recommend award or hold, and draft clarifications."""
    raw_exps = json.loads(exposures_json)
    raw_bids = json.loads(bids_json)
    context = json.loads(context_json)
    exposures = [BidExposure.model_validate(x) for x in raw_exps]
    bids = [BidTerms.model_validate(x) for x in raw_bids]
    result = _level_commercial(exposures, bids, context)
    return result.model_dump(mode="json")


@mcp.tool()
def extract_scope(doc_path: str, bid_id: str | None = None, offline: bool = False) -> dict[str, Any]:
    """Extract and verify scope inclusions, exclusions, and itemized prices from one quote in data/ or out/."""
    resolved = _resolve_allowed_path(doc_path)
    result = _extract_scope(resolved, bid_id=bid_id, offline=offline)
    return result.model_dump(mode="json")


@mcp.tool()
def level_scope(
    bid_scopes_json: str,
    bid_terms_json: str,
    context_json: str,
) -> dict[str, Any]:
    """Align bid scopes onto one matrix, price non-overlapping gaps from peer evidence, and draft clarifications."""
    raw_scopes = json.loads(bid_scopes_json)
    raw_terms = json.loads(bid_terms_json)
    context = json.loads(context_json)
    bid_scopes = [BidScope.model_validate(x) for x in raw_scopes]
    bid_terms = [BidTerms.model_validate(x) for x in raw_terms]
    result = _level_scope(bid_scopes, bid_terms, context)
    return result.model_dump(mode="json")


@mcp.tool()
def review_package(
    package_dir: str,
    out_dir: str | None = None,
    offline: bool = False,
) -> dict[str, Any]:
    """Run the full commercial & scope review on a package folder and write review.json + report.html."""
    pkg_resolved = _resolve_allowed_path(package_dir)
    if out_dir is not None:
        out_resolved = _resolve_allowed_path(out_dir, allow_missing=True)
    else:
        out_resolved = _resolve_allowed_path(f"out/{pkg_resolved.name}", allow_missing=True)

    review = _review_package(pkg_resolved, out_dir=out_resolved, offline=offline)
    return review.model_dump(mode="json")


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
