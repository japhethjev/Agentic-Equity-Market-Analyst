"""LangGraph workflow for SEC financial statement analysis."""

import logging
from decimal import DecimalException
from typing import TypedDict

from langgraph.graph import StateGraph, START, END

from tools.financial_statements.agent_presentation import prepare_financial_statement_tables
from tools.financial_statements.agent_validation import validate_all_financial_statements
from tools.financial_statements.sec_edgar import get_company_facts


from tools.financial_statements.income_statement_annual import (
    build_annual_income_statements,
)
from tools.financial_statements.income_statement_quarterly import (
    build_quarterly_income_statements,
)
from tools.financial_statements.income_statement_ttm import (
    build_ttm_income_statements,
)

from tools.financial_statements.balance_sheet import extract_balance_sheet
from tools.financial_statements.normalization import normalize_balance_sheet

from tools.financial_statements.cash_flow import extract_cash_flow
from tools.financial_statements.normalization import normalize_quarterly_cash_flow

from tools.financial_statements.cash_flow_annual import normalize_annual_cash_flow
from tools.financial_statements.cash_flow_ttm import calculate_cash_flow_ttm

LOGGER = logging.getLogger(__name__)


class FinancialStatementsState(TypedDict, total=False):
    ticker: str
    cik: int
    company_facts: dict
    statement_coverage: dict
    statement_issues: list[dict]
    annual_income_statements: list[dict]
    quarterly_income_statements: list[dict]
    ttm_income_statements: list[dict]
    balance_sheets: list[dict]
    annual_cash_flows: list[dict]
    quarterly_cash_flows: list[dict]
    ttm_cash_flows: list[dict]
    extracted_cash_flows: dict
    tables: dict
    validation: dict


def retrieve_company_facts(state: FinancialStatementsState) -> dict:
    """Retrieve SEC company facts using the company's CIK."""
    cik = int(state["cik"])

    if cik <= 0:
        raise ValueError("CIK must be a positive integer")

    facts = get_company_facts(cik)
    taxonomies = facts.get("facts", {})
    return {
        "cik": cik,
        "ticker": state["ticker"].strip().upper(),
        "company_facts": facts,
        "statement_coverage": {
            "status": "us_gaap_available" if taxonomies.get("us-gaap") else "unsupported",
            "taxonomies": sorted(taxonomies),
        },
    }



def preserve_statement_results(stage, operation, fallback, issues):
    """Keep completed statement groups when a related calculation fails."""
    try:
        return operation()
    except (ValueError, KeyError, TypeError, DecimalException) as error:
        LOGGER.warning("Issuer statement stage %s failed", stage, exc_info=True)
        issues.append({"stage": stage, "error_kind": type(error).__name__})
        return fallback


def construct_income_statements(state: FinancialStatementsState) -> dict:
    """Construct annual, quarterly and TTM income statements independently."""
    facts = state["company_facts"]
    issues = list(state.get("statement_issues", []))
    annual = preserve_statement_results(
        "annual income statements", lambda: build_annual_income_statements(facts, years=5), [], issues,
    )
    quarterly = preserve_statement_results(
        "quarterly income statements", lambda: build_quarterly_income_statements(facts, quarters=12), [], issues,
    )
    ttm = preserve_statement_results(
        "trailing income statements", lambda: build_ttm_income_statements(quarterly), [], issues,
    )

    return {
        "annual_income_statements": annual,
        "quarterly_income_statements": quarterly,
        "ttm_income_statements": ttm,
        "statement_issues": issues,
    }


def construct_balance_sheets(state: FinancialStatementsState) -> dict:
    """Extract and normalize SEC balance sheet observations."""
    extracted = extract_balance_sheet(
        state["company_facts"],
        periods=24,
    )
    return {
        "balance_sheets": normalize_balance_sheet(extracted),
    }


def construct_quarterly_cash_flows(
    state: FinancialStatementsState,
) -> dict:
    """Extract and normalize the latest 12 quarterly cash flow statements."""
    extracted = extract_cash_flow(
        state["company_facts"],
        quarters=12,
    )

    return {
        "quarterly_cash_flows": normalize_quarterly_cash_flow(extracted),
        "extracted_cash_flows": extracted,
    }


def construct_annual_cash_flows(
    state: FinancialStatementsState,
) -> dict:
    """Construct SEC-reported annual cash-flow statements."""
    return {
        "annual_cash_flows": normalize_annual_cash_flow(
            state["extracted_cash_flows"]
        )
    }


def construct_ttm_cash_flows(
    state: FinancialStatementsState,
) -> dict:
    """Calculate rolling TTM cash flows for available quarterly periods."""
    quarterly = state["quarterly_cash_flows"]
    extracted = state["extracted_cash_flows"]

    ttm_statements = []

    for statement in quarterly[:9]:
        period_end = statement["period_end"]
        metrics = calculate_cash_flow_ttm(extracted, period_end)

        ttm_statements.append({
            "period_end": period_end,
            "period_type": "ttm",
            "metrics": metrics,
        })

    return {"ttm_cash_flows": ttm_statements}



def validate_financial_statements(state: FinancialStatementsState) -> dict:
    """Validate all constructed financial statements."""
    return {
        "validation": validate_all_financial_statements(state)
    }



def present_financial_statements(state: FinancialStatementsState) -> dict:
    """Generate investor-ready financial statement tables."""
    return {
        "tables": prepare_financial_statement_tables(state)
    }


def optional_statement_node(stage, operation, fallback):
    def run(state):
        issues = list(state.get("statement_issues", []))
        result = preserve_statement_results(stage, lambda: operation(state), fallback, issues)
        return {**result, "statement_issues": issues}

    return run


def build_financial_statements_agent():
    """Compile the initial financial statements workflow."""
    graph = StateGraph(FinancialStatementsState)

    graph.add_node("retrieve_company_facts", retrieve_company_facts)
    graph.add_node("construct_income_statements", construct_income_statements)

    graph.add_node(
        "construct_balance_sheets",
        optional_statement_node("balance sheets", construct_balance_sheets, {"balance_sheets": []}),
    )

    graph.add_node(
        "construct_quarterly_cash_flows",
        optional_statement_node("quarterly cash flows", construct_quarterly_cash_flows, {"quarterly_cash_flows": [], "extracted_cash_flows": {}}),
    )

    graph.add_node(
        "construct_annual_cash_flows",
        optional_statement_node("annual cash flows", construct_annual_cash_flows, {"annual_cash_flows": []}),
    )
    graph.add_node(
        "construct_ttm_cash_flows",
        optional_statement_node("trailing cash flows", construct_ttm_cash_flows, {"ttm_cash_flows": []}),
    )
    graph.add_node(
        "validate_financial_statements",
        optional_statement_node("statement validation", validate_financial_statements, {"validation": {"status": "unavailable"}}),
    )
    graph.add_node(
        "present_financial_statements",
        optional_statement_node("statement presentation", present_financial_statements, {"tables": {}}),
    )

    graph.add_edge(START, "retrieve_company_facts")
    graph.add_edge("retrieve_company_facts", "construct_income_statements")
    graph.add_edge("construct_income_statements", "construct_balance_sheets")
    graph.add_edge("construct_balance_sheets", "construct_quarterly_cash_flows")
    graph.add_edge("construct_quarterly_cash_flows", "construct_annual_cash_flows")
    graph.add_edge("construct_annual_cash_flows", "construct_ttm_cash_flows")
    graph.add_edge("construct_ttm_cash_flows", "validate_financial_statements")
    graph.add_edge("validate_financial_statements", "present_financial_statements")
    graph.add_edge("present_financial_statements", END)

    return graph.compile()


financial_statements_agent = build_financial_statements_agent()
