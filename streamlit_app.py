"""Browser interface for the live NVIDIA valuation agent."""

import logging
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

import streamlit as st

from agents.valuation_agent import valuation_agent

LOGGER = logging.getLogger(__name__)


def run_valuation(as_of):
    with TemporaryDirectory(prefix="web-valuation-") as output:
        result = valuation_agent.invoke({
            "ticker": "NVDA",
            "as_of": as_of,
            "output_dir": Path(output),
        })
        return {
            "market": result["market"],
            "scenarios": {
                name: values["per_share"]
                for name, values in result["valuation"]["results"].items()
            },
            "pdf": Path(result["artifacts"]["report"]).read_bytes(),
            "xlsx": Path(result["artifacts"]["workbook"]).read_bytes(),
        }


def main():
    st.set_page_config(page_title="Agentic Equity Market Analyst", page_icon="📊")
    st.title("Agentic Equity Market Analyst")
    st.header("NVIDIA equity valuation")
    st.write("Run a live discounted cash flow analysis and download the report and Excel model.")

    yesterday = datetime.now(ZoneInfo("America/New_York")).date() - timedelta(days=1)
    with st.form("valuation_request"):
        as_of = st.date_input(
            "Valuation date",
            value=min(date(2026, 11, 25), yesterday),
            max_value=yesterday,
            help="The model uses a completed market close within NVIDIA's Q3-to-Q4 reporting window.",
        )
        submitted = st.form_submit_button("Run NVIDIA valuation", type="primary")

    if submitted:
        st.session_state.pop("valuation", None)
        try:
            with st.spinner("Fetching market data and generating the report…"):
                st.session_state["valuation"] = run_valuation(as_of)
        except ValueError as exc:
            st.error(str(exc))
        except Exception:
            LOGGER.exception("NVIDIA valuation failed")
            st.error("The valuation could not be completed. Check the server logs for details.")

    if result := st.session_state.get("valuation"):
        market = result["market"]
        st.subheader(f"Valuation at the {market['close_date']:%d %B %Y} close")
        st.caption(f"Reference close: ${market['price']:,.2f} per share")
        for column, (name, value) in zip(st.columns(3), result["scenarios"].items()):
            column.metric(f"{name} case", f"${value:,.2f}")

        stem = f"NVIDIA-{market['close_date']}"
        report, model = st.columns(2)
        report.download_button(
            "Download PDF report", result["pdf"], f"{stem}-valuation.pdf", "application/pdf"
        )
        model.download_button(
            "Download Excel model",
            result["xlsx"],
            f"{stem}-valuation.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )


if __name__ == "__main__":
    main()
