"""Reuse completed debates when the verified evidence stays the same."""

from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from threading import Lock

from market_sources import IST
from nse_debate import DebatePacket


def evidence_rows(packet):
    """Ignore PDF byte hashes and routine listings while tracking what a citation attests to."""
    return {
        (entry.filing.url, entry.finding.id.rsplit(":", 1)[-1]): (
            entry.filing.published, entry.finding.statement, entry.finding.url,
            entry.finding.citation, entry.finding.observations, entry.context,
        )
        for entry in packet.entries
    }


def evidence_changes(previous, current):
    old, new = evidence_rows(previous), evidence_rows(current)
    changes = []
    for key, (published, statement, *_rest) in new.items():
        if old.get(key) != new[key]:
            label = "Changed" if key in old else "Added"
            changes.append(f"{label} · {published:%d %b %Y} · {statement}")
    for key, (published, statement, *_rest) in old.items():
        if key not in new:
            changes.append(f"Removed · {published:%d %b %Y} · {statement}")
    return tuple(changes)


@dataclass(frozen=True)
class SavedDebate:
    packet: DebatePacket
    debate: dict
    completed_at: datetime
    changes: tuple[str, ...] = ()


@dataclass(frozen=True)
class DebateReview:
    saved: SavedDebate | None
    packet: DebatePacket | None
    status: str


class DebateHistory:
    def __init__(self, *, max_entries=128):
        self._runs = OrderedDict()
        self._lock = Lock()
        self._company_locks = tuple(Lock() for _ in range(32))
        self._max_entries = max_entries

    def latest(self, symbol):
        with self._lock:
            saved = self._runs.get(symbol)
            if saved is not None:
                self._runs.move_to_end(symbol)
            return saved

    def review(self, symbol, collect, generate):
        """Check-and-run is serialized per symbol across browser sessions."""
        with self._company_locks[hash(symbol) % len(self._company_locks)]:
            previous = self.latest(symbol)
            packet, unavailable_urls = collect()
            cited_sources = {entry.filing.url for entry in previous.packet.entries} if previous else set()
            if packet is None or cited_sources.intersection(unavailable_urls):
                return DebateReview(previous, packet, "unavailable")
            if previous and evidence_rows(previous.packet) == evidence_rows(packet):
                return DebateReview(previous, packet, "reused")
            if len(packet.entries) < 2:
                return DebateReview(previous, packet, "insufficient")
            if generate is None:
                return DebateReview(previous, packet, "pending")
            debate = generate(packet)
            if debate is None:
                return DebateReview(previous, packet, "pending")
            changes = evidence_changes(previous.packet, packet) if previous else ()
            saved = SavedDebate(packet, debate, datetime.now(IST), changes)
            with self._lock:
                self._runs[symbol] = saved
                self._runs.move_to_end(symbol)
                if len(self._runs) > self._max_entries:
                    self._runs.popitem(last=False)
            return DebateReview(saved, packet, "generated")
