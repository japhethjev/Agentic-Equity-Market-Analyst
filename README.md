# Agentic Equity Market Analyst

A multi-agent AI application for equity market research,
financial analysis, risk assessment and valuation.

## Initial development milestone

Market Data Agent:
- Retrieve historical stock prices
- Calculate daily simple and logarithmic returns
- Calculate cumulative returns and volatility
- Generate interactive price and return charts

## Technology

Python, LangGraph, Pandas, NumPy, Plotly and FastAPI (planned).

## Live NVIDIA valuation

The valuation agent retrieves SEC filings and the latest eligible NVIDIA Q3
earnings exhibit, Yahoo Finance price history, and the FRED 10-year Treasury
yield. It calculates bear, base and bull DCFs, a reverse DCF, and sensitivity
checks, then writes a PDF report and a formula-backed Excel workbook.

Install the Python dependencies and set `SEC_USER_AGENT` to your organization
or application name and monitored contact email. The workflow needs HTTPS
access to `data.sec.gov`, `www.sec.gov`, Yahoo Finance, and
`fred.stlouisfed.org`.

```bash
python -m pip install -r requirements.txt
python -m agents.valuation_agent NVDA --as-of 2026-11-25
```

Omit `--as-of` to use the latest close through the previous New York calendar
day. Use `--output-dir` to choose where completed runs are saved. The current
forecast policy supports NVIDIA's Q3-to-Q4 valuation window. The workflow
fails if a newer reporting period is available or the exhibit format has
changed. Forecast and risk assumptions live in `tools/valuation/dcf.py` and
can also be edited in each scenario sheet of the generated workbook. Rerun
the agent to recompute the report-time reverse DCF.

## Run the valuation in a browser

After installing the requirements and configuring `SEC_USER_AGENT`, start
Streamlit from the repository root:

```bash
python -m streamlit run streamlit_app.py
```

Open the URL printed by Streamlit. Use the preselected **25 November 2026**
date to reproduce the verified NVIDIA run. Click **Run NVIDIA valuation** to
see the three scenarios and download the PDF and Excel files.

To host the same app with Streamlit Community Cloud, select this repository
and branch, choose `streamlit_app.py` as the entry point, and select Python
3.12. Add `SEC_USER_AGENT` as a top-level secret so Streamlit exposes it as
an environment variable. The host must be able to reach SEC EDGAR, Yahoo
Finance, and FRED over HTTPS.
