"""Build a small, dated debate packet from verified NSE attachments."""

from dataclasses import dataclass, replace

from filing_research import Finding, FinancialObservation
from nse_discovery import Filing
from nse_filing_evidence import FilingCheck


MAX_UPDATES = 2
MAX_FINANCIAL_ROWS = 3
EXTRA_FINANCIAL_METRICS = ("profit after tax", "total expenses", "operating profit", "finance costs")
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
class FilingReview:
    filing: Filing
    selected: int
    notes: tuple[str, ...]


@dataclass(frozen=True)
class DebatePacket:
    entries: tuple[DebateFinding, ...]
    baseline: Filing | None
    updates: tuple[Filing, ...]
    limitations: tuple[str, ...]
    filings: tuple[FilingReview, ...] = ()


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


def metric_name(row):
    return (row.statement.casefold().removeprefix("consolidated ").removeprefix("standalone ")
            .removesuffix(" (reporting scope unspecified)").strip())


def unique_financial_rows(rows):
    selected = {}
    for row in rows:
        metric = metric_name(row)
        if metric in {"pat", "net profit"}:
            metric = "profit after tax"
        key = (row.observations[0].scope, metric)
        selected.setdefault(key, row)
    return selected


def prepare_debate(checks: tuple[tuple[Filing, FilingCheck], ...]) -> DebatePacket:
    """Prefer the latest reported period and add at most two newer supported events."""
    ordered = sorted(checks, key=lambda pair: pair[0].published, reverse=True)
    results = []
    for filing, check in ordered:
        rows = tuple(finding for finding in check.findings if finding.observations) if check.document_date else ()
        if rows:
            latest = max(item.ended for row in rows for item in row.observations)
            current = tuple(row for row in rows if any(item.ended == latest for item in row.observations))
            consolidated = tuple(row for row in current if row.observations[0].scope == "consolidated")
            standalone = tuple(row for row in current if row.observations[0].scope == "standalone")
            primary = consolidated or current
            if len(unique_financial_rows(primary)) < 2 <= len(unique_financial_rows(standalone)):
                primary = standalone
            results.append((latest, filing, unique_financial_rows(primary)))

    entries, updates, limitations = [], [], []
    baseline = None
    if results:
        latest, baseline, rows = max(results, key=lambda pair: (
            len(pair[2]) >= 2, pair[0],
            pair[1].category.strip().casefold() not in {"press release", "media release"}, pair[1].published,
        ))
        primary_keys = tuple(rows)[:MAX_FINANCIAL_ROWS]
        scope = primary_keys[0][0]
        periods = {item.period for item in rows[primary_keys[0]].observations if item.ended == latest}
        extra_keys = [
            key for metric in EXTRA_FINANCIAL_METRICS
            if (key := (scope, metric)) in rows and key not in primary_keys
            and any(item.ended == latest and item.period in periods for item in rows[key].observations)
        ]
        entries.extend(financial_entry(baseline, rows[key]) for key in (*primary_keys, *extra_keys[:2]))
        if any(period > latest for period, _, _ in results):
            limitations.append("Newer results had only one verified row. The debate uses the latest period with enough verified figures.")
        if any(filing.results_candidate and filing.published > baseline.published
               and filing.published.date() > baseline.published.date()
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
    filing_reviews = []
    for filing, check in ordered:
        selected = sum(entry.filing == filing for entry in entries)
        notes = check.notes
        if not selected and check.findings:
            if any(row.observations for row in check.findings):
                reason = "The debate selected another financial baseline or reporting scope."
            elif baseline and filing.published <= baseline.published:
                reason = "The update was published at or before the selected financial baseline."
            else:
                reason = "The verified findings did not qualify as new, supported material updates."
            notes = (reason, *notes)
        elif not selected and not notes:
            notes = ("The attachment yielded no verified findings.",)
        filing_reviews.append(FilingReview(filing, selected, notes))
    return DebatePacket(tuple(entries), baseline, tuple(updates), tuple(limitations), tuple(filing_reviews))
