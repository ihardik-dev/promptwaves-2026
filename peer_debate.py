"""Dated analyst cases and source locators for the four peer companies."""

from dataclasses import dataclass, replace

from company_sources import COMPANIES, Evidence


@dataclass(frozen=True)
class Argument:
    fact: str
    source: Evidence
    locator: str
    inference: str
    reply: str


@dataclass(frozen=True)
class Debate:
    # The three entries are the upside, downside and risk analysts in order.
    arguments: tuple[Argument, Argument, Argument]
    thesis: str
    strongest_objection: str
    revision_trigger: str

    def available(self, as_of):
        return all(argument.source.visible(as_of) for argument in self.arguments)

    @property
    def cutoff(self):
        return max(argument.source.published for argument in self.arguments)


_, bank_results, bank_call = COMPANIES["HDFCBANK"].evidence
_, tcs_results, tcs_call = COMPANIES["TCS"].evidence
_, airtel_results, airtel_call = COMPANIES["BHARTIARTL"].evidence
_, hul_results, hul_call = COMPANIES["HINDUNILVR"].evidence


DEBATES = {
    "HDFCBANK": Debate(
        (
            Argument(
                "Standalone net interest income grew year over year.", bank_results, "Page 1 · Profit & Loss Account",
                "Income from the lending and funding spread supports the earnings case.",
                "Lower treasury gains matter for this quarter. Watch the lending spread across several quarters to judge recurring earnings.",
            ),
            Argument(
                "Treasury trading gains were lower than in the prior-year quarter.", bank_results, "Page 1 · Other income",
                "Growth in the lending business can be partly offset by other income lines.",
                "Higher interest income helps. I’d also track how much of total income growth survives weaker treasury gains.",
            ),
            Argument(
                "Management identified uneven monsoons when discussing agricultural lending.", bank_call, "Page 6 · Agricultural lending Q&A",
                "Credit costs could vary by region. The comment identifies an exposure to watch.",
                "Income growth alone tells us little about the performance of farm loans. Compare it with subsequent arrears and provisions.",
            ),
        ),
        "The bank’s lending spread income supports the quarter. Lower treasury gains and agricultural credit exposure keep the view cautious.",
        "The downside analyst points to weaker treasury gains as an immediate offset to the interest-income growth.",
        "Compare deposit costs, net interest margin and agricultural credit provisions in the next results.",
    ),
    "TCS": Debate(
        (
            Argument(
                "Consolidated revenue increased year over year in US dollars.", tcs_results, "Q2 FY27 highlights · Revenue",
                "Growth in reported sales supports the case for continued demand.",
                "Client scrutiny can slow future bookings. The reported sales growth still tells us what TCS delivered this quarter.",
            ),
            Argument(
                "Management said clients continued to scrutinize discretionary projects without near-term value.",
                tcs_call, "Page 3 · Management remarks on demand",
                "Some projects may take longer to win or start, which would slow revenue conversion.",
                "The revenue result is encouraging. I’d wait to see whether clients approve and start those discretionary projects.",
            ),
            Argument(
                "The release reports quarterly contract value separately from revenue.", tcs_results, "Q2 FY27 highlights · Total contract value",
                "A signed deal only becomes revenue as work is delivered under the contract.",
                "Use revenue and margins to check how much of the order book has translated into delivered work.",
            ),
        ),
        "Revenue growth supports the TCS case. Client scrutiny and the timing of deal conversion limit what we can infer about the next quarter.",
        "The downside analyst highlights discretionary spending as the clearest near-term uncertainty.",
        "Check which signed deals start generating revenue and how the operating margin moves as they ramp up.",
    ),
    "BHARTIARTL": Debate(
        (
            Argument(
                "India mobile revenue and average revenue per user rose year over year.",
                airtel_results, "Page 2 · Q2 FY27 performance",
                "Higher revenue per user supports the case for better monetization.",
                "Investment absorbs cash up front. Higher revenue per user helps make that investment productive if the trend persists.",
            ),
            Argument(
                "Airtel reported capital spending and a separate land investment for Indian data-center expansion.",
                replace(airtel_results, url=airtel_results.url.split("#")[0] + "#page=1"), "Page 1 · Q2 FY27 highlights",
                "Large investments can weigh on free cash flow while new capacity is built.",
                "The mobile operation is growing. I’d still check free cash flow after the full investment program.",
            ),
            Argument(
                "Management tied India mobile growth to a shift toward higher-value offerings.",
                airtel_call, "Page 2 · Opening remarks",
                "That strategy depends on customers continuing to choose and retain higher-value plans.",
                "Track revenue per user alongside customer additions and retention to see whether premium plans are sticking.",
            ),
        ),
        "India mobile monetization supports the Airtel case. The cash payoff depends on sustained customer demand and how much the expansion costs.",
        "The downside analyst’s capital-spending point matters because sales growth and cash generation can diverge.",
        "Look for continued mobile revenue gains alongside positive free cash flow after capital spending.",
    ),
    "HINDUNILVR": Debate(
        (
            Argument(
                "Hindustan Unilever reported growth in underlying sales and volumes.", hul_results, "Quarterly results · Performance highlights",
                "Higher volumes support the case that demand contributed to growth.",
                "Flat reported profit deserves attention. Check profit before exceptional items alongside unit volumes.",
            ),
            Argument(
                "Reported profit after tax was flat. The company attributed the comparison to a prior-year tax gain.",
                hul_results, "Quarterly results · Reported profit after tax",
                "The reported comparison alone gives a limited view of how much growth reached shareholders’ earnings.",
                "The volume growth is encouraging. I’d compare reported and underlying margins before treating it as a durable profit gain.",
            ),
            Argument(
                "Management discussed a lag between rising Home Care costs and pricing.",
                replace(hul_call, url="https://www.hul.co.in/files/hul-sq-26-earnings-call-transcript.pdf#page=19"),
                "PDF page 19 · Home Care Q&A",
                "Higher input costs can squeeze margins while prices catch up.",
                "Volume growth can help spread costs. The next Home Care margin shows whether it compensated for the pricing lag.",
            ),
        ),
        "Sales and volume show healthy demand. A prior-year tax gain affects the profit comparison, and the Home Care pricing lag is worth watching.",
        "The risk analyst identifies an ongoing margin issue that the prior-year tax gain alone cannot explain.",
        "Check whether Home Care margins recover while underlying volume keeps growing.",
    ),
}
