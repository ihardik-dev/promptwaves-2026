"""Build a small, dated debate packet from verified NSE attachments."""

from dataclasses import dataclass, replace

from filing_research import Finding, FinancialObservation
from nse_discovery import Filing
from nse_filing_evidence import FilingCheck


MAX_UPDATES = 2
MAX_FINANCIAL_ROWS = 3
MAX_UPDATE_FINDINGS = 2
MATERIAL_DISCLOSURES = frozenset({
    "transaction-completed", "tax-penalty", "tax-appeal", "tax-operations",
    "dot-penalty", "dot-impact", "dot-response", "esg-rating",
})


@dataclass(frozen=True)
class DebateFinding:
    filing: Filing
    finding: Finding
    context: str = ""


@dataclass(frozen=True)
class DebatePacket:
    entries: tuple[DebateFinding, ...]
    baseline: Filing | None
    updates: tuple[Filing, ...]
    limitations: tuple[str, ...]


def describe_observations(observations: tuple[FinancialObservation, ...]):
    return "; ".join(
        f"{item.period} {item.ended:%d %b %Y}: {item.reported_value} {item.unit}"
        for item in observations
    )


def financial_entry(filing, finding):
    observations = finding.observations
    latest = max(observations, key=lambda item: (item.ended, item.period == "Quarter ended"))
    peers = sorted(
        (item for item in observations if item.period == latest.period and item.ended < latest.ended),
        key=lambda item: (item.ended.month == latest.ended.month, item.ended),
        reverse=True,
    )
    comparison = (latest, *peers[:1])
    remaining = tuple(item for item in observations if item not in comparison)
    summary = f"{finding.statement} — {describe_observations(comparison)}."
    context = f"Additional values in the same row: {describe_observations(remaining[:2])}." if remaining else ""
    return DebateFinding(filing, replace(finding, statement=summary), context)


def prepare_debate(checks: tuple[tuple[Filing, FilingCheck], ...]) -> DebatePacket:
    """Prefer the latest reported period and add at most two newer supported events."""
    ordered = sorted(checks, key=lambda pair: pair[0].published, reverse=True)
    results = []
    for filing, check in ordered:
        rows = tuple(finding for finding in check.findings if finding.observations) if check.document_date else ()
        if rows:
            latest = max(item.ended for row in rows for item in row.observations)
            results.append((latest, filing, rows))

    entries, updates, limitations = [], [], []
    baseline = None
    if results:
        latest, baseline, rows = max(results, key=lambda pair: (pair[0], pair[1].published))
        rows = tuple(row for row in rows if any(item.ended == latest for item in row.observations))
        consolidated = tuple(row for row in rows if row.observations[0].scope == "consolidated")
        primary = consolidated or rows
        entries.extend(financial_entry(baseline, row) for row in primary[:MAX_FINANCIAL_ROWS])
        if any(filing.results_candidate and filing.published > baseline.published
               and not any(row.observations for row in check.findings) for filing, check in ordered):
            limitations.append("A newer results candidate did not yield verified financial figures.")
    else:
        limitations.append("No verified financial baseline was found in the available filings.")

    seen = set()
    for filing, check in ordered:
        if len(updates) == MAX_UPDATES or (baseline and filing.published <= baseline.published):
            break
        if not check.document_date:
            continue
        start = len(entries)
        for finding in check.findings:
            if finding.id.rsplit(":", 1)[-1] not in MATERIAL_DISCLOSURES or finding.statement in seen:
                continue
            seen.add(finding.statement)
            passage = finding.passage
            excerpt = passage.excerpt if passage else ""
            context = f'Issuer wording: "{excerpt}"' if excerpt and len(excerpt) <= 160 else ""
            entries.append(DebateFinding(filing, finding, context))
            if len(entries) - start == MAX_UPDATE_FINDINGS:
                break
        if len(entries) > start:
            updates.append(filing)
    if not updates:
        limitations.append("No newer material update yielded verified findings supported by the extractor."
                           if baseline else "No material update yielded verified findings supported by the extractor.")
    return DebatePacket(tuple(entries), baseline, tuple(updates), tuple(limitations))
