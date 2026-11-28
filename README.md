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

## Solvency and valuation ratios

Pass the Financial Statements Agent output to the Financial Analysis Agent.
The coordinating Valuation Agent joins SEC statements with the Market Data
Agent's closes for historical price ratios.

```python
from agents.valuation_agent import valuation_agent

report = valuation_agent.invoke({"ticker": "AAPL"})["valuation_report"]
```

SEC requests require `SEC_USER_AGENT` in the environment or in a root `.env`
file. Historical results pair Market Data Agent closes with subsequently
reported or restated financials and should be treated as retrospective
comparisons.

- **Solvency** covers annual, quarterly and trailing-12-month (TTM) reporting
  dates. It includes total liabilities to assets, total liabilities to equity,
  reported long-term debt to equity, equity to assets and operating-income
  interest coverage. Long-term debt uses the reported aggregate when present.
- **Valuation** covers annual and TTM reporting dates. P/E uses diluted EPS.
  P/B and P/S use market capitalization estimated from the closing price and
  period-end shares outstanding. Weighted-average shares are used in EPS only.

The result includes `solvency` and `valuation` histories, their corresponding
`*_validation` summaries and `*_tables`. Missing inputs and economically
invalid denominators produce `N/A` table entries with a status in the histories.

## Live data ingestion

The Market Data Agent uses `yfinance` for adjusted daily OHLCV. The Financial
Statements Agent uses SEC EDGAR Company Facts. For live use:

1. In a restricted environment, allow outbound HTTPS to `data.sec.gov` and
   the Yahoo Finance hosts used by `yfinance`: `query1.finance.yahoo.com`,
   `query2.finance.yahoo.com`, `fc.yahoo.com`, `guce.yahoo.com`,
   `consent.yahoo.com`, and `finance.yahoo.com`.
2. Set `SEC_USER_AGENT` in your environment or in a repo-root `.env` file.
   Use your application or organisation name followed by a monitored contact email.
3. Run the uncached live check from the repo root. The default company is Apple.

   ```bash
   python -m agents.live_smoke --ticker AAPL --cik 320193
   ```

The smoke check runs both agents, reports each result, and exits nonzero if
either check fails. The regular pytest suite uses fixtures without live calls.

Optionally set `INGESTION_CACHE_DIR` in the process environment to a writable
directory. SEC Company Facts are cached by CIK for 24 hours, and validated
adjusted price history is cached by ticker and effective date range for 15
minutes. Entries include retrieval timestamps. Expired or unreadable entries
are refreshed on demand. Leaving the variable unset disables this cache.

Provider errors identify proxy, TLS, rate limit, timeout, HTTP, and response
failures when the client exposes them. Eligible transient failures get up to
three attempts, honoring exposed `Retry-After` values. If the provider requests
a wait longer than 30 seconds, the request fails so callers can retry later.

## Macro Environment Agent

The third research workflow scans four areas relevant to a company's industry
and operating markets: fiscal policy, monetary policy, sovereign risk, and
political news. It ranks recent industry and company matches ahead of general
country context. Each possible business impact links back to dated evidence.
The impact statements are conditional scenarios for research, including
effects on earnings, demand, costs, financing, and country exposure.

```python
from agents.macro_environment_agent import macro_environment_agent

result = macro_environment_agent.invoke({
    "ticker": "AAPL",
    "company_name": "Apple",
    "industry": "consumer electronics",
    "markets": ["US", "CN"],
    "keywords": ["smartphones", "semiconductors", "device manufacturing"],
    "lookback_days": 90,
})
briefing = result["macro_briefing"]
```

The default scan uses the Federal Reserve monetary policy feed and public
business news feeds from Bloomberg, CNN Business, The Wall Street Journal,
and Sky News. The agent classifies relevant publisher reports by macro topic
and reads public HTML descriptions from eligible article pages. It keeps the
feed summary if the page lacks a useful description or access is denied.
Each scan attempts at most four article pages, restricted to the configured
publisher hosts. Set `scan_publisher_news=False` to skip news publishers.

Live access requires outbound HTTPS for the feed hosts
`feeds.bloomberg.com`, `rss.cnn.com`, `feeds.a.dj.com`, and
`feeds.skynews.com`, and the relevant article hosts configured in
`tools/macro_news.py`. Source status records feed and article access errors.
Publishers may change or restrict these endpoints.

For fuller coverage, configure trusted fiscal, monetary, sovereign risk, and
political news sources for the relevant countries at deployment. These can include
finance ministries and central banks, public sovereign assessments and
rating releases, and political or regulatory reporting. Instantiate
`build_macro_environment_agent(feeds=(...))` with `MacroFeed(name, url,
category, markets)` entries and allow outbound HTTPS to their hosts. Feed
categories are `fiscal_policy`, `monetary_policy`, `sovereign_risk`, and
`political_news`. Use `business_news` for general publisher feeds that need
topic classification. Set `article_hosts` on those feeds to enable public
page scraping for their exact hostnames. Tag international feeds as `GLOBAL`. Global reports need a company or industry keyword match for inclusion.

The same workflow accepts `supplied_evidence` for analyst notes or data from
other connectors. Each record uses `title`, `source`, `url` (HTTPS),
`published_on` (ISO date), `category`, `markets`, and optional `summary`.
Use `build_macro_environment_agent(feeds=())` for an entirely offline run and
`as_of` to set the publication cutoff. Feed history depends on what the
provider still publishes. Use archived evidence for historical runs.

Pass `macro_briefing` to a coordinating agent. It has a versioned schema,
one section per scan area, evidence IDs with source URLs, potential impact
channels, and source status. A failed feed or missing area is reflected in
the coverage status. Treat external titles and summaries as source data and
verify significant policy claims against the linked documents.

## Market and Competitor Agent

Run a competitive scan for a company and its operating markets.

```python
from agents.market_competitor_agent import market_competitor_agent

briefing = market_competitor_agent.invoke({
    "ticker": "AAPL",
    "company_name": "Apple",
    "aliases": ["Apple Inc."],
    "industry": "consumer electronics",
    "markets": ["US", "GB"],
})["competitor_briefing"]
```

The agent scans the same configured publisher feeds as the Macro Environment
Agent. It looks for explicit rivalry language in headlines and summaries,
including named competitor products when the wording identifies them.
The Valuation Agent can consume `competitor_briefing`, which contains ranked
competitors, competing products, comparable shares, threats, citations, and
source status. Ranking reflects the number of distinct cited reports. Threats
describe potential effects on margins, demand, distribution, and retention.

For quantitative comparisons, configure a trusted HTTPS CSV export with
`build_market_competitor_agent(share_sources=(MarketShareSource(name, url),))`.
Import `MarketShareSource` from `tools.competitive_sources`. The CSV needs
`company,share_pct,market,geography,period_end,basis,published_on` columns,
with optional `title`. Enter percentages on a 0–100 scale, dates in ISO format,
geographies as two-letter country codes or `GLOBAL`, and bases as `units`,
`revenue`, or `subscribers`. Each CSV should represent one publisher dataset.

You can also pass `supplied_evidence`. Every record needs `type`, `title`,
`source`, `url` (HTTPS), and `published_on`, with optional `summary`.
Use `type="rivalry"` with `competitor` and optional `competitor_product` and
`company_product`. Use `type="market_share"` with the same share fields as
the CSV. An offline workflow can be built with `feeds=()`.

Share gaps are shown in percentage points and are calculated within the same
cited report, market, geography, reporting date, and measurement basis.
Without a comparable report, share coverage is shown as missing. The agent
uses feed headlines and descriptions for qualitative signals, so discovery
depends on the reports available during the scan.

## Valuation Agent and company valuation report

The Valuation Agent runs four research branches in parallel. The financial branch
passes SEC statements through the Financial Analysis Agent before synthesis.
The report includes market performance, financial fundamentals and ratios,
cited macro and competitive impacts, DCF scenarios, and comparable-company valuation.

```python
from agents.valuation_agent import valuation_agent

result = valuation_agent.invoke({
    "ticker": "AAPL",
    "cik": 320193,
    "company_name": "Apple",
    "industry": "consumer electronics",
    "markets": ["US", "CN"],
    "keywords": ["smartphones", "semiconductors"],
})
print(result["report_markdown"])
structured_report = result["valuation_report"]
```

The Market Data Agent supplies the reference price, adjusted chart prices
and the closes for historical valuation multiples. The latter use the last
available trading close on or before the fiscal period-end, within seven
calendar days. Periods before a detected split are left open until the price
and reported share basis can be reconciled.
The initial report contains a DCF draft. Read
`result["valuation_report"]["dcf_review"]` for assumptions and provenance.
Complete assumptions produce a provisional estimate before approval. The draft
can prefill reported shares outstanding and the latest available USD market
close. A missing or incompatible market quote leaves the reference price
and upside or downside unavailable. When comparable TTM revenue is available, it anchors
suggested cash-flow growth rates. Discount rates and terminal growth are
illustrative. The financial workflow also prefills a historical FCFF proxy and disclosed net
debt when matching SEC data are available. It calculates FCFF from operating
cash flow less capex plus interest after tax, and uses reported interest expense
as a proxy when cash interest is unavailable. Net debt uses disclosed borrowings
less cash and cash equivalents. These figures retain filing provenance and can
be overridden during review. Missing source facts leave the relevant field open.

Use `review_valuation` to edit or approve that exact research snapshot
without running the agents again. Pass `approved=False` to save edits
and recalculate any provisional estimate, or `approved=True` to approve the reviewed
assumptions. Invalid or incomplete inputs send the draft back for revision.

```python
from agents.valuation_agent import review_valuation

# Values come from the review form or from a reviewed forecast model.
edited_draft = review_valuation(result, approved=False, edits={
    "base_fcff": reviewed_fcff,
    "net_debt": reviewed_net_debt,
    "scenarios": {"base": {"wacc": reviewed_wacc}},
})
print(edited_draft["report_markdown"])

# Submit after reviewing the displayed inputs and scenarios.
published = review_valuation(edited_draft, approved=True)
```

Optional `dcf_assumptions` on the initial invocation prefill the draft.
They still go through review. Assumption fields include:

- `base_fcff` for normalized annual unlevered free cash flow, in USD.
- `net_debt` in USD, with net cash represented by a negative value.
- `shares_outstanding` on the same share basis as the comparison price.
- `forecast_years` (defaults to five) and `terminal_growth` as a decimal rate.
- `scenarios` keyed by scenario name, with `fcff_growth`, `wacc`, and an
  optional `rationale` for each. Rates use decimal notation, such as
  `"0.09"` for 9%.

The DCF uses end-of-year discounting and a perpetual-growth terminal value.
It deducts net debt from enterprise value and floors modeled equity at zero.
It reports the share of enterprise value attributable to the terminal value.
Set the growth and discount assumptions using your research judgement. The
report maps macro and competitor evidence to assumptions to review and leaves
the DCF unavailable when required inputs are missing. When interest data
are incomplete, the report can use SEC operating cash flow minus capex as a
provisional starting proxy and explicitly discloses that it remains after
financing interest.

### Relative valuation and price target

Supply comparable-company observations via `peer_comparables`. Each entry needs
`company`, `multiple` (`price_to_earnings`, `price_to_sales`, or
`price_to_book`), `value` (a positive multiple), `url` (HTTPS source),
`as_of` (ISO observation date), and `basis` (`ttm` for earnings and sales,
`latest_book` for book value). Choose peers with comparable businesses and
accounting definitions. The model applies each median multiple from at least
two distinct peers with observations in the past 120 days to the matching
positive target financial metric. It takes the median of available relative
estimates.

The combined price target weights the relative estimate and base DCF equally.
It uses the median DCF scenario if no scenario is named `base`. If only one
method can be calculated, the report identifies that method. The report uses
the latest available unadjusted USD market close as the reference price and
shows the quote date. Upside or downside equals target divided by reference
price, minus one. A missing or non-USD market quote leaves the percentage
unavailable.

Use `macro_evidence` and `competitor_evidence` to supplement the live scans.
For a fully offline run, pass `research_outputs` with the original agent
outputs under `market_data`, `macro_environment`, and `market_competitor`.
The `financial_research` entry holds a mapping with `statements` and
`analysis`. Supplied outputs skip the corresponding live branch. Live
research requires provider network access and `SEC_USER_AGENT`. The report
records coverage gaps and preserves outputs from the remaining branches
when one source fails.

## Final Report Agent and PDF export

Pass in the Valuation Agent's full result to retain the adjusted price series,
financial tables, scenario results, market-share comparisons and sources.

```python
from agents.final_report_agent import (
    export_final_report, final_report_agent, review_report_cover,
)

draft = final_report_agent.invoke({"valuation_output": result})["report_draft"]
print(draft["cover"])

reviewed = review_report_cover(draft, {
    "title": "Equity Valuation Report",
    "subtitle": "Investment committee review",
    "author": "Research Team",
    "date": "2026-11-27",
    "theme": "emerald",
})
# Call after the user submits the reviewed cover.
pdf_path = export_final_report(reviewed, "company-valuation.pdf", submitted=True)
```

Use `ocean`, `orchid`, or `emerald` as the theme. The export is an A4 PDF
with an editable cover, paginated tables, vector charts, and clickable
source links. Charts are included when their underlying data are present.
The PDF includes the implied price target, method breakdown, dated reference
price and upside or downside when available. It labels a target based on
unapproved DCF assumptions as provisional. Exporting the PDF preserves the
underlying DCF approval status.

For command-line use, save the prepared `report_draft` as JSON to retain
the available price observations and cover settings. The CLI also accepts the
structured `valuation_report` directly. Run the command without `--submit` to
review the cover values and with `--submit` to export.

```bash
python -m agents.final_report_agent report-draft.json --author "Research Team" --theme orchid
python -m agents.final_report_agent report-draft.json --author "Research Team" --theme orchid \
  --output company-valuation.pdf --submit
```

### U.S. ticker-based research

A company research run can start with a ticker. The coordinating Valuation
Agent resolves the SEC issuer, company name, and industry description before
running the four upstream workflows. The result retains each branch's full
output alongside the valuation report.

```python
from agents.valuation_agent import valuation_agent

result = valuation_agent.invoke({"ticker": "MSFT"})
```

Supply `markets` to describe actual operating geographies. The default is
U.S. listing context. SEC resolution uses `www.sec.gov` for the exchange
directory and `data.sec.gov` for submissions and Company Facts. The lookup
accepts dot or hyphen share-class notation and flags missing or ambiguous
mappings. A known `cik` can be supplied with company and industry metadata.
Listings without an SEC match can still receive market and news research.

Listing coverage and evidence coverage vary by issuer. Financial ratio
analysis currently uses USD U.S. GAAP facts and domestic reporting periods.
Foreign private issuers with IFRS-only facts, funds and recent listings can
have statement gaps. Market-share reports and comparable-company multiples
require source coverage for the relevant industry and period. Feed coverage
depends on the publishers and datasets configured for the run.

### Evidence reconciliation

The Valuation Agent waits for the four research branches, then runs an
evidence check before modeling. Evidence issues appear in the structured
report, Markdown and PDF, with the affected calculation named. Unavailable
news feeds are coverage gaps. Conflicting SEC identifiers or incompatible
financial units exclude the affected financial snapshot from the report.
A resolved issuer with several listing symbols needs a financial snapshot
with a matching `share_class_ticker` before a per-share valuation can proceed.
This field should identify the basis of the financial snapshot and share
count. A quote in an incompatible currency blocks comparison with the
market price. DCF review preserves those model restrictions.

The PDF opens with a target, reference price, and upside or downside summary.
Its DCF appendix shows forecast cash flows and discount factors, the enterprise
to equity bridge, and a WACC and terminal-growth sensitivity table. The source
section shows SEC accessions and trailing-12-month input dates when available,
alongside coverage gaps and linked research references.

## Run the web app

Install the requirements, configure the SEC contact, then launch Streamlit:

```bash
python -m pip install -r requirements.txt
python -m streamlit run streamlit_app.py
```

Enter a U.S. ticker to run the four-agent research workflow, review DCF
assumptions, and export a themed PDF. The PDF includes six months of
available price history and dotted scenario paths when compatible inputs are
available. On Streamlit Community Cloud, choose `streamlit_app.py` and Python
3.12, then set `SEC_USER_AGENT` as a top-level secret. Live results depend on
the host's outbound access and data coverage for the issuer.

The optional peer comparables table accepts one sourced observation per row.
Choose P/E, P/S, or P/B and enter the company, multiple value, observation
date, and source URL. Use trailing multiples for P/E and P/S and latest
reported book value for P/B. Blank or incomplete peer rows leave the other
research branches available.

To check Yahoo Finance across several U.S. listings from the app's host:

```bash
python -m agents.live_smoke --market-only --ticker MSFT BRK.B XOM
```

The check reports a dated quote and daily close count for each ticker. The
Market Data Agent accepts any valid U.S. listing symbol, including dot or
hyphen share-class notation. Recent listings retain their available quotes
even when there is too little history for volatility. Coverage still depends
on Yahoo Finance and the runtime's network access.

### How the research reaches the valuation report

The Financial Analysis Agent emits SEC-derived DCF starting inputs with
filing provenance. The Valuation Agent projects five years of free cash flow
by default for each reviewed scenario, discounts those forecasts, and includes
the forecast rows and DCF bridge in the PDF. Missing inputs are reported.

**Macro environment catalysts** shows relevant Fed and business-publisher
developments by policy area, with dated evidence and the possible effect
on valuation assumptions. **Competition and industry positioning** shows
cited rival products, threats, and market share where comparable figures are
available. Publisher scans include CNN Business, Bloomberg, The New York
Times, Sky News, and The Wall Street Journal.

Once a rival has been identified from cited evidence, the competitor agent
checks matching configured company newsrooms for product announcements. Use
`CompetitorFeed(company, url, topics)` with
`build_market_competitor_agent(competitor_feeds=(...))` to configure additional
official RSS or Atom feeds for your sector. A newsroom announcement is a
company claim. Research access depends on each provider and the host's
network policy.

The web form accepts an optional Yahoo Finance industry classification and
comma-separated macro policy topics. Leave the industry at **Detect from
ticker** to use Yahoo Finance's classification. The Market Data Agent screens
U.S. equities in that industry by market capitalization and samples up to
eight distinct peers excluding the issuer. It reports the median, average,
and count of usable positive multiples. Relative valuation uses the median
when at least two peers support a multiple. This is a sample benchmark.
You can override the peer observations in the research form. Missing vendor
data is reported as a coverage gap.

The browser research form requires a company name or ticker and a Yahoo
Finance industry or sector. Yahoo's U.S. equity screener supplies the peer
sample. The report shows peer median, average, and sample count for available
P/E, P/S, P/B, and provider-reported PEG. The price-based multiples feed the
relative target; PEG cross-checks growth-adjusted pricing without counting
the same earnings information twice in the blended price target. The web
report and PDF include concise investment commentary tied to the available
results and source coverage.

For relative valuation, the Market Data Agent retrieves the resolved ticker's
Yahoo Finance trailing EPS, trailing revenue per share, and book value per
share. The report identifies the provider and observation date for each
input. An eligible SEC metric can fill a missing Yahoo field. The report
shows each method's peer count and the reason when an estimate is unavailable.
