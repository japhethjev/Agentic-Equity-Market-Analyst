"""Browser interface for U.S. company valuation."""

import json
import logging
from pathlib import Path
from tempfile import TemporaryDirectory

import streamlit as st

from agents.final_report_agent import export_final_report, final_report_agent
from agents.valuation_agent import review_valuation, valuation_agent

LOGGER = logging.getLogger(__name__)


def company_page():
    st.header("U.S. company valuation")
    with st.form("company_research"):
        ticker = st.text_input("U.S. ticker", placeholder="Enter a ticker, e.g. MSFT")
        markets = st.text_input("Operating markets", "US", help="Comma-separated country codes.")
        with st.expander("Research inputs"):
            industry = st.text_input("Industry override")
            comparable_input = st.text_area(
                "Peer comparables (JSON)", help="Optional sourced peer observations, as described in the README.",
            )
        submitted = st.form_submit_button("Run research", type="primary")

    if submitted:
        st.session_state.pop("company_research_result", None)
        st.session_state.pop("company_pdf", None)
        try:
            comparables = json.loads(comparable_input) if comparable_input.strip() else []
            if not isinstance(comparables, list) or any(not isinstance(item, dict) for item in comparables):
                raise ValueError("Peer comparables must be a JSON array of records.")
            with st.spinner("Running the four research workflows…"):
                result = valuation_agent.invoke({
                    "ticker": ticker, "industry": industry,
                    "markets": [code.strip() for code in markets.split(",") if code.strip()],
                    "peer_comparables": comparables,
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
                for name, note in review["provenance"].items():
                    st.caption(f"{name.replace('_', ' ').capitalize()} · {note['explanation']}")
                fcff = st.text_input("Normalized unlevered free cash flow (USD)", str(assumptions["base_fcff"] or ""))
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
