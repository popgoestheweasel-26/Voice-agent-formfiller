"""Demo catalog used to seed SQLite on first start.

These are stand-ins for the real application's lookup data (clients, deals, companies,
research). In a real integration, replace Catalog's data source with the application's
own search endpoints. Duplicates such as the two "John Smith" entries and the several
"Equity Research" items are deliberate: they exercise the clarification paths.
"""

from __future__ import annotations

# (id, kind, label, sublabel, aliases)
SEED_OPTIONS: list[tuple[str, str, str, str | None, list[str]]] = [
    # Fund clients and company executives
    ("cli-001", "clients", "ABC Capital", "Fund Client", ["ABC"]),
    ("cli-002", "clients", "ABC Capital Management", "Fund Client", []),
    ("cli-003", "clients", "Bluewater Asset Management", "Fund Client", ["Bluewater"]),
    ("cli-004", "clients", "Granite Peak Investors", "Fund Client", ["Granite Peak"]),
    ("cli-005", "clients", "Northwind Pension Fund", "Fund Client", []),
    ("cli-006", "clients", "John Smith", "Portfolio Manager, ABC Capital", []),
    ("cli-007", "clients", "John Smith", "CFO, Northwind Holdings", []),
    ("cli-008", "clients", "Sarah Chen", "CEO, Contoso Ltd", []),
    ("cli-009", "clients", "Priya Patel", "Analyst, Bluewater Asset Management", []),
    ("cli-010", "clients", "Michael Brown", "CFO, XYZ Finance", ["Mike Brown"]),
    ("cli-011", "clients", "Rahul Sharma", "Director, ABC Technologies, Mumbai", []),
    ("cli-012", "clients", "Rahul Sharma", "VP Finance, Sunrise Capital, Delhi", []),
    # Deals
    ("deal-001", "deals", "Contoso Ltd - Series C Placement", "Open", []),
    ("deal-002", "deals", "Northwind Holdings - IPO 2027", "Open", ["Northwind IPO"]),
    ("deal-003", "deals", "XYZ Finance - Senior Bond Issue", "Open", ["XYZ bond"]),
    ("deal-004", "deals", "ABC Capital - Block Trade", "Closed", []),
    ("deal-005", "deals", "ABC Technologies - Enterprise Software Deal", "Open", ["Enterprise Software Deal", "Enterprise Software"]),
    # Companies
    ("co-001", "companies", "ABC Capital", "Asset Manager", []),
    ("co-002", "companies", "XYZ Finance", "Financial Services", []),
    ("co-003", "companies", "XYZ Financial Group", "Financial Services", []),
    ("co-004", "companies", "Northwind Holdings", "Industrials", ["Northwind"]),
    ("co-005", "companies", "Contoso Ltd", "Technology", ["Contoso"]),
    ("co-006", "companies", "Fabrikam Inc", "Consumer", ["Fabrikam"]),
    ("co-007", "companies", "Apple Inc", "Technology", ["Apple"]),
    ("co-008", "companies", "Microsoft Corp", "Technology", ["Microsoft"]),
    ("co-009", "companies", "HSBC Holdings plc", "Banks", ["HSBC"]),
    ("co-010", "companies", "Barclays plc", "Banks", ["Barclays"]),
    ("co-011", "companies", "ABC Technologies", "Technology", ["ABC Tech"]),
    ("co-012", "companies", "Sunrise Capital", "Asset Manager", []),
    # Research
    ("res-001", "research", "Global Equity Research - 2027 Outlook", "Published 2026-12-15", []),
    ("res-002", "research", "Equity Research - European Banks Update", "Published 2026-11-28", []),
    ("res-003", "research", "Fixed Income Strategy Weekly", "Published 2026-12-19", ["FI weekly"]),
    ("res-004", "research", "Technology Sector Deep Dive", "Published 2026-10-02", ["tech deep dive"]),
    ("res-005", "research", "Macro Monthly - December 2026", "Published 2026-12-01", ["macro monthly"]),
    ("res-006", "research", "ESG Ratings Review", "Published 2026-09-12", ["ESG review"]),
]
