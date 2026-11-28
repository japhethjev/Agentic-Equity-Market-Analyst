"""Browser interface for U.S. company valuation."""

import json
import logging
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd
import streamlit as st

from agents.final_report_agent import export_final_report, final_report_agent
from agents.valuation_agent import review_valuation, valuation_agent
from tools.industry_market_data import industry_labels, sector_labels
from tools.macro_sources import is_https_url
from tools.relative_valuation import positive

LOGGER = logging.getLogger(__name__)


PEER_MULTIPLES = {
    "P/E": "price_to_earnings",
    "P/S": "price_to_sales",
    "P/B": "price_to_book",
}


def peer_observations(rows):
    """Convert complete editor rows into observations accepted by the valuation agent."""
    observations, skipped = [], []
    for position, row in enumerate(rows, 1):
        cells = {key: value for key, value in row.items() if pd.notna(value) and str(value).strip()}
        if not cells:
            continue
        name = str(cells.get("company", "")).strip()
        url = str(cells.get("url", "")).strip()
        multiple = PEER_MULTIPLES.get(cells.get("multiple"))
        value = positive(cells.get("value"))
        try:
            as_of = date.fromisoformat(str(cells.get("as_of", ""))[:10]).isoformat()
        except ValueError:
            as_of = None
        if not (name and multiple and value and as_of and is_https_url(url)):
            skipped.append(position)
            continue
        observations.append({
            "company": name, "multiple": multiple, "value": str(value),
            "as_of": as_of, "url": url, "basis": "latest_book" if multiple == "price_to_book" else "ttm",
        })
    return observations, skipped


def peer_editor():
    st.caption(
        "Optional. Add one sourced multiple per peer per row. "
        "Use two distinct companies per multiple. Leave the table blank to use the Yahoo Finance industry sample."
    )
    empty = pd.DataFrame({
        "company": pd.Series(dtype="str"), "multiple": pd.Series(dtype="str"),
        "value": pd.Series(dtype="float"), "as_of": pd.Series(dtype="datetime64[ns]"),
        "url": pd.Series(dtype="str"),
    })
    return st.data_editor(
        empty, key="peer_comparable_rows", num_rows="dynamic", hide_index=True,
        column_config={
            "company": st.column_config.TextColumn("Peer company"),
            "multiple": st.column_config.SelectboxColumn("Multiple", options=list(PEER_MULTIPLES)),
            "value": st.column_config.NumberColumn("Value (×)", min_value=0.0, format="%.2f"),
            "as_of": st.column_config.DateColumn("Observation date", format="YYYY-MM-DD"),
            "url": st.column_config.LinkColumn("Source URL"),
        },
    )


def company_page():
    st.header("U.S. company valuation")
    with st.form("company_research"):
        ticker = st.text_input("U.S. ticker or company name", placeholder="e.g. MSFT or Microsoft")
        markets = st.text_input("Operating markets", "US", help="Comma-separated country codes.")
        industry = st.selectbox(
            "Industry or sector", ["", *sorted(set(industry_labels()) | set(sector_labels()))],
            format_func=lambda value: value or "Select an industry or sector",
            help="Required. This determines the Yahoo Finance peer sample and research brief.",
        )
        topics = st.text_input(
            "Suggested macro policy topics", placeholder="e.g. tariffs, interest rates, data-center regulation",
            help="Optional comma-separated topics for the Macro Environment Agent.",
        )
        with st.expander("Override peer comparables"):
            peer_rows = peer_editor()
        submitted = st.form_submit_button("Run research", type="primary")

    if submitted:
        st.session_state.pop("company_research_result", None)
        st.session_state.pop("company_pdf", None)
        try:
            if not ticker.strip() or not industry:
                raise ValueError("Enter a company name or ticker and select an industry or sector.")
            comparables, skipped = peer_observations(peer_rows.to_dict("records"))
            if skipped:
                skipped_rows = ", ".join(str(row) for row in skipped)
                st.warning(
                    f"Skipped peer rows {skipped_rows}. Enter a company, multiple, positive value, "
                    "observation date and HTTPS source for each row. Research will continue."
                )
            with st.spinner("Running the four research workflows…"):
                result = valuation_agent.invoke({
                    "ticker": ticker, "resolve_listing": True, "industry": industry,
                    "markets": [code.strip() for code in markets.split(",") if code.strip()],
                    "peer_comparables": comparables,
                    "keywords": [topic.strip() for topic in topics.split(",") if topic.strip()],
                })
            st.session_state["company_research_result"] = result
        except (ValueError, OSError) as error:
            st.error(str(error))
        except Exception:
            LOGGER.exception("Company research failed")
            st.error("Company research failed. Check the server logs for details.")

    result = st.session_state.get("company_research_result")
    if result is None:
        return

    report = result["valuation_report"]
    review = report["dcf_review"]
    if review["status"] != "approved":
        with st.expander("Review DCF assumptions"):
            assumptions = review["assumptions"]
            with st.form("review_dcf"):
                st.caption("SEC-derived inputs are prefilled when available. Edit only the figures you want to adjust.")
                for name, note in review["provenance"].items():
                    period = f" · {note['period_end']}" if note.get("period_end") else ""
                    st.caption(f"{name.replace('_', ' ').capitalize()}{period} · {note['explanation']}")
                    if note.get("accessions"):
                        st.caption("SEC accessions " + ", ".join(note["accessions"]))
                fcff = st.text_input("Starting unlevered free cash flow (USD)", "" if assumptions["base_fcff"] is None else str(assumptions["base_fcff"]))
                debt = st.text_input("Net debt (USD)", "" if assumptions["net_debt"] is None else str(assumptions["net_debt"]))
                shares = st.text_input("Shares outstanding", str(assumptions["shares_outstanding"] or ""))
                growth = st.text_input("Terminal growth (decimal)", str(assumptions["terminal_growth"]))
                scenarios_json = st.text_area("Scenarios (JSON, decimal rates)", json.dumps(assumptions["scenarios"], indent=2))
                approved = st.form_submit_button("Approve reviewed assumptions")
            if approved:
                try:
                    scenarios = json.loads(scenarios_json)
                    if not isinstance(scenarios, dict):
                        raise ValueError("Scenarios must be a JSON object.")
                    edits = {
                        "base_fcff": fcff, "net_debt": debt, "shares_outstanding": shares,
                        "terminal_growth": growth,
                        "scenarios": {**dict.fromkeys(assumptions["scenarios"]), **scenarios},
                    }
                    st.session_state["company_research_result"] = review_valuation(result, approved=True, edits=edits)
                    st.session_state.pop("company_pdf", None)
                    st.rerun()
                except (ValueError, TypeError) as error:
                    st.error(str(error))
    if review.get("validation_error"):
        st.warning(review["validation_error"])

    st.markdown(result["report_markdown"])
    st.subheader("Export the report")
    draft = final_report_agent.invoke({"valuation_output": result})["report_draft"]
    cover = draft["cover"]
    with st.form("company_pdf_export"):
        title = st.text_input("Report title", cover["title"])
        subtitle = st.text_input("Subtitle", cover["subtitle"])
        author = st.text_input("Author", cover["author"])
        date_text = st.text_input("Report date (YYYY-MM-DD)", cover["date"])
        theme = st.selectbox("Colour theme", ["ocean", "orchid", "emerald"])
        export = st.form_submit_button("Generate PDF")
    if export:
        st.session_state.pop("company_pdf", None)
        try:
            draft = final_report_agent.invoke({
                "valuation_output": result,
                "cover": dict(title=title, subtitle=subtitle, author=author, date=date_text, theme=theme),
            })["report_draft"]
            with TemporaryDirectory(prefix="company-report-") as folder:
                path = export_final_report(draft, Path(folder) / "report.pdf", submitted=True)
                st.session_state["company_pdf"] = path.read_bytes()
        except (ValueError, OSError) as error:
            st.error(str(error))
    if pdf := st.session_state.get("company_pdf"):
        st.download_button("Download PDF report", pdf, f"{report['company']['ticker']}-valuation.pdf", "application/pdf")


def main():
    st.set_page_config(page_title="Agentic Equity Market Analyst", page_icon="📊")
    st.title("Agentic Equity Market Analyst")
    company_page()


if __name__ == "__main__":
    main()
