"""Coordinate the four research workflows and synthesize a company valuation."""

import logging
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from agents.financial_analysis_agent import financial_analysis_agent, prepare_dcf_starting_inputs
from agents.financial_statements_agent import financial_statements_agent
from agents.macro_environment_agent import macro_environment_agent
from agents.market_competitor_agent import market_competitor_agent
from agents.market_data_agent import market_data_agent
from tools.company_valuation import build_report
from tools.dcf_review import draft_dcf, update_provisional_dcf
from tools.dcf_review import review_valuation as review_valuation
from tools.fiscal_market_prices import match_fiscal_closes
from tools.ingestion import IngestionError
from tools.relative_valuation import relative_valuation, update_price_target
from tools.us_issuers import listing_symbol, resolve_us_issuer
from tools.valuation_evidence import reconcile_evidence
from tools.valuation_report import render_report


class ValuationAgentState(TypedDict, total=False):
    ticker: str
    resolve_listing: bool
    cik: int
    company_name: str
    industry: str
    markets: list[str]
    aliases: list[str]
    keywords: list[str]
    macro_evidence: list[dict]
    competitor_evidence: list[dict]
    fiscal_prices: dict
    dcf_assumptions: dict
    peer_comparables: list[dict]
    research_outputs: dict
    company_context: dict
    market_data: dict
    financial_research: dict
    macro_environment: dict
    market_competitor: dict
    evidence_check: dict
    valuation_report: dict
    report_markdown: str


LOGGER = logging.getLogger(__name__)

BRANCHES = ("market_data", "financial_research", "macro_environment", "market_competitor")


def prepare(state):
    query = state.get("ticker")
    strict_lookup = state.get("resolve_listing", False)
    ticker = None if strict_lookup else listing_symbol(query)
    company = state.get("company_name", "").strip()
    industry = state.get("industry", "").strip()
    cik = state.get("cik")
    if cik is not None and (type(cik) is not int or cik <= 0):
        raise ValueError("CIK must be a positive integer.")

    supplied = state.get("research_outputs", {})
    needs_issuer = strict_lookup or (
        (cik is None and "financial_research" not in supplied)
        or (not (company and industry) and (
            "macro_environment" not in supplied or "market_competitor" not in supplied
        ))
    )
    issuer = {"status": "supplied"} if cik else {"status": "not_requested"}
    if needs_issuer:
        try:
            issuer = resolve_us_issuer(query if strict_lookup else ticker)
        except IngestionError as error:
            if strict_lookup:
                raise
            issuer = {"status": "unavailable", "error_kind": error.kind}
        else:
            if cik is not None and cik != issuer["cik"]:
                raise ValueError("The supplied CIK does not match the SEC listing for this ticker.")
            cik = issuer["cik"]
            ticker = issuer.get("ticker") or ticker

    markets = sorted({item.strip().upper() for item in state.get("markets", ["US"])})
    if not markets or any(len(item) != 2 or not item.isascii() or not item.isalpha() for item in markets):
        raise ValueError("Operating markets must be two-letter country codes.")
    return {"company_context": {
        "ticker": ticker, "company_name": issuer.get("name") or company or ticker,
        "industry": industry or issuer.get("industry") or "Industry unavailable",
        "markets": markets, "cik": cik, "issuer": issuer,
        "market_scope": "user_supplied" if "markets" in state else "us_listing_default",
    }}


def read_branch(name, state, run, *, briefing_key=None):
    """Use a supplied output or run a workflow and capture its coverage."""
    supplied = state.get("research_outputs", {})
    mode = "supplied" if name in supplied else "live"
    try:
        result = supplied[name] if mode == "supplied" else run()
        if not isinstance(result, dict) or not result:
            raise ValueError("Empty research output.")
        briefing = result.get(briefing_key, {}) if briefing_key else {}
        if briefing_key and not briefing:
            raise ValueError("Expected a research briefing.")
        status = "available"
        if briefing and briefing.get("status") != "evidence_available":
            status = "partial" if briefing.get("evidence") else "unavailable"
        if name == "financial_research":
            statements = result.get("statements", {})
            if not statements and not result.get("analysis"):
                raise ValueError("Expected statements or ratio analysis.")
            if statements.get("statement_coverage", {}).get("status") == "unsupported":
                status = "unavailable"
            elif statements.get("statement_issues") or not any(statements.get(key) for key in (
                "annual_income_statements", "ttm_income_statements", "balance_sheets", "ttm_cash_flows",
            )) or (mode == "supplied" and not result.get("analysis")):
                status = "partial"
        elif name == "market_data" and (
            not result.get("statistics") or result["statistics"].get("status") == "limited_history"
        ):
            status = "partial"

        if briefing_key:
            identity = briefing.get("company", {})
        elif name == "financial_research":
            identity = result.get("statements") or result.get("analysis") or {}
        else:
            identity = result
        ticker = identity.get("ticker")
        if ticker and listing_symbol(ticker) != state["company_context"]["ticker"]:
            raise IngestionError("Research output", "security_mismatch", "Ticker does not match the company under review.")
    except IngestionError as error:
        return {name: {"_status": {"status": "failed", "mode": mode, "error_kind": error.kind}}}
    except (ValueError, KeyError, TypeError, OSError) as error:
        LOGGER.warning("Research branch %s failed", name, exc_info=True)
        return {name: {"_status": {"status": "failed", "mode": mode, "error_kind": type(error).__name__}}}
    return {name: {**result, "_status": {"status": status, "mode": mode}}}


def build_valuation_agent(
    market=market_data_agent,
    statements=financial_statements_agent,
    analysis=financial_analysis_agent,
    macro=macro_environment_agent,
    competitor=market_competitor_agent,
):
    """Compile the research graph. Custom workflows may supply extra data sources."""

    def run_market(state):
        return read_branch(
            "market_data", state, lambda: market.invoke({
                "ticker": state["company_context"]["ticker"],
                "industry": state.get("industry", "").strip(), "include_industry_peers": True,
                "company_name": state["company_context"]["company_name"],
            }),
        )

    def run_financial(state):
        def run():
            context = state["company_context"]
            if context["cik"] is None:
                raise IngestionError("Financial research", "missing_cik", "An SEC issuer CIK is required.")
            result = statements.invoke({"ticker": context["ticker"], "cik": context["cik"]})
            return {"statements": result}

        return read_branch("financial_research", state, run)

    def run_macro(state):
        return read_branch(
            "macro_environment", state,
            lambda: macro.invoke({
                **state["company_context"], "keywords": state.get("keywords", []),
                "supplied_evidence": state.get("macro_evidence", []),
            }),
            briefing_key="macro_briefing",
        )

    def run_competitor(state):
        return read_branch(
            "market_competitor", state,
            lambda: competitor.invoke({
                **state["company_context"], "aliases": state.get("aliases", []),
                "supplied_evidence": state.get("competitor_evidence", []),
            }),
            briefing_key="competitor_briefing",
        )

    def check_evidence(state):
        return {"evidence_check": reconcile_evidence(
            state["company_context"], {name: state[name] for name in BRANCHES},
        )}

    def complete_financial_analysis(state):
        branch = state["financial_research"]
        snapshot = branch.get("statements", {})
        evidence = state["evidence_check"]
        prices = {}
        if not {"upside", "relative"}.intersection(evidence["blocked_methods"]):
            prices = match_fiscal_closes(state["market_data"], snapshot)

        ratios = dict(branch.get("analysis", {}))
        # Discard imported multiples. Their prices may come from a different feed.
        for key in ("valuation", "valuation_validation", "valuation_tables"):
            ratios.pop(key, None)
        if snapshot and "relative" not in evidence["blocked_methods"]:
            try:
                ratios = analysis.invoke({
                    **snapshot,
                    "valuation_prices": {period: item["price"] for period, item in prices.items()},
                })
            except (ValueError, KeyError, TypeError, OSError) as error:
                LOGGER.warning("Financial ratio analysis failed", exc_info=True)
                return {"financial_research": {
                    **branch, "analysis": {**ratios, **prepare_dcf_starting_inputs(snapshot)},
                    "analysis_error": type(error).__name__,
                    "_status": {**branch["_status"], "status": "partial"},
                }, "fiscal_prices": prices}
        return {"financial_research": {**branch, "analysis": ratios}, "fiscal_prices": prices}

    def synthesize(state):
        outputs = {name: state[name] for name in BRANCHES}
        evidence = state["evidence_check"]
        incompatible_financials = {
            "issuer_mismatch", "security_mismatch", "financial_currency_mismatch", "financial_unit_mismatch",
        }
        if any(
            issue["code"] in incompatible_financials and "relative" in issue["applies_to"]
            for issue in evidence["issues"]
        ):
            outputs["financial_research"] = {
                "_status": {**outputs["financial_research"]["_status"], "status": "excluded"},
            }
        report = build_report(state["company_context"], outputs)
        report["evidence_check"] = evidence
        report["market"]["fiscal_prices"] = state["fiscal_prices"]
        report["dcf_review"] = draft_dcf(
            outputs["financial_research"].get("statements", {}),
            state.get("dcf_assumptions"),
            starting_inputs=outputs["financial_research"].get("analysis", {}).get("dcf_starting_inputs"),
        )
        benchmarks = outputs["market_data"].get("industry_benchmarks", {})
        report["market"]["industry_benchmarks"] = benchmarks
        peers = state.get("peer_comparables") or [
            item for item in benchmarks.get("observations", [])
            if item["multiple"] != "price_earnings_to_growth"
        ]
        report["relative_valuation"] = relative_valuation(report, peers)
        report["relative_valuation"]["peer_source"] = (
            "User-supplied peer observations" if state.get("peer_comparables") else "Yahoo Finance industry sample"
        )
        update_provisional_dcf(report)
        update_price_target(report)
        return {"valuation_report": report, "report_markdown": render_report(report)}

    graph = StateGraph(ValuationAgentState)
    graph.add_node("prepare", prepare)
    graph.add_node("check_evidence", check_evidence)
    graph.add_node("complete_financial_analysis", complete_financial_analysis)
    graph.add_node("synthesize", synthesize)
    graph.add_edge(START, "prepare")
    for name, runner in zip(BRANCHES, (run_market, run_financial, run_macro, run_competitor)):
        graph.add_node(f"collect_{name}", runner)
        graph.add_edge("prepare", f"collect_{name}")
    graph.add_edge([f"collect_{name}" for name in BRANCHES], "check_evidence")
    graph.add_edge("check_evidence", "complete_financial_analysis")
    graph.add_edge("complete_financial_analysis", "synthesize")
    graph.add_edge("synthesize", END)
    return graph.compile()


valuation_agent = build_valuation_agent()
