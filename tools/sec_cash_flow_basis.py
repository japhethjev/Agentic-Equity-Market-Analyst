"""Match filed SEC cash-flow facts without relying on reconstructed quarters."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from tools.financial_analysis.statement_ratios import finite_decimal


CAPEX_TAGS = (
    "PaymentsToAcquirePropertyPlantAndEquipment",
    "PaymentsToAcquireProductiveAssets",
)
CFO_TAG = "NetCashProvidedByUsedInOperatingActivities"
INTEREST_TAGS = ("InterestPaidNet", "InterestPaid")


def filed_durations(facts, tag):
    today = datetime.now(UTC).date()
    rows = {}
    for item in facts.get(tag, {}).get("units", {}).get("USD", []):
        if item.get("form") not in {"10-K", "10-K/A", "10-Q", "10-Q/A"} or not item.get("accn"):
            continue
        try:
            start, end, filed = (date.fromisoformat(item[key]) for key in ("start", "end", "filed"))
        except (KeyError, TypeError, ValueError):
            continue
        value = finite_decimal(item.get("val"))
        if value is None or not start <= end <= filed <= today:
            continue
        key = (start, end)
        rank = (filed, item["accn"])
        previous = rows.get(key)
        if previous is None or rank > previous["rank"]:
            rows[key] = {"value": value, "accession": item["accn"], "rank": rank}
    return rows


def filed_cash_flow_bases(statements):
    """Yield annual and full-year-plus-YTD filing bases with matching periods."""
    facts = statements.get("company_facts", {}).get("facts", {}).get("us-gaap", {})
    operating = filed_durations(facts, CFO_TAG)
    for capex_tag in CAPEX_TAGS:
        capex = filed_durations(facts, capex_tag)
        aligned = operating.keys() & capex.keys()
        for start, end in sorted(aligned):
            if not 350 <= (end - start).days + 1 <= 380:
                continue
            annual = (start, end)
            yield end, capex_tag, ((annual, 1),), operating, capex
            for period in aligned:
                current_start, current_end = period
                duration = (current_end - current_start).days + 1
                if current_start != end + timedelta(days=1) or not 70 <= duration <= 300:
                    continue
                previous = [
                    key for key in aligned if key[0] == start and abs((key[1] - start).days + 1 - duration) <= 7
                ]
                if previous:
                    prior = min(previous, key=lambda key: (abs((key[1] - start).days + 1 - duration), key[1]))
                    yield current_end, capex_tag, ((annual, 1), (period, 1), (prior, -1)), operating, capex


def raw_sec_cash_flow_estimate(statements):
    facts = statements.get("company_facts", {}).get("facts", {}).get("us-gaap", {})
    interest_sources = [filed_durations(facts, tag) for tag in INTEREST_TAGS]
    candidates = []
    for end, tag, parts, operating, capex in filed_cash_flow_bases(statements):
        cfo = sum(operating[key]["value"] * sign for key, sign in parts)
        capital_spend = sum(capex[key]["value"] * sign for key, sign in parts)
        if capital_spend < 0 or any(capex[key]["value"] < 0 for key, _ in parts):
            continue
        estimate = cfo - capital_spend
        sources = {dataset[key]["accession"] for dataset in (operating, capex) for key, _ in parts}
        components = {"operating_cash_flow": str(cfo), "cash_capex": str(capital_spend)}
        financing = "No aligned cash interest was available. The proxy remains after financing interest."
        for interest in interest_sources:
            if not all(key in interest for key, _ in parts):
                continue
            value = sum(interest[key]["value"] * sign for key, sign in parts)
            if value < 0:
                continue
            estimate += value * Decimal(".79")
            sources.update(interest[key]["accession"] for key, _ in parts)
            components.update(interest_addback_before_tax=str(value), tax_rate="0.21")
            financing = "Cash interest was added back after an illustrative 21% federal tax adjustment."
            break

        basis = "Full-year filed cash flows" if len(parts) == 1 else "Trailing cash flow from filed full year plus current YTD less prior YTD"
        candidates.append((end, tag, estimate, {
            "source": "sec_derived", "period_end": end.isoformat(), "accessions": sorted(sources),
            "components": components, "capex_tag": tag,
            "periods": [{"start": first.isoformat(), "end": last.isoformat(), "sign": sign}
                        for (first, last), sign in parts],
            "explanation": f"{basis}. Matched USD operating cash flow less capex ({tag}). {financing}",
        }))
    if not candidates:
        return None
    _, _, estimate, note = max(candidates, key=lambda item: (item[0], item[1] == CAPEX_TAGS[0]))
    return estimate, note
