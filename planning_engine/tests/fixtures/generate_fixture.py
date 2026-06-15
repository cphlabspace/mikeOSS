"""Generate tests/fixtures/sample_export.txt — a synthetic 50-SKU NAV/BC
export with realistic European formatting (Latin-1, semicolons, dot
thousands separators, comma decimals).

Deterministic on purpose: every edge case from the spec gets at least
one SKU, and the file doubles as living documentation of the format.

Run:  python tests/fixtures/generate_fixture.py
"""

from __future__ import annotations

from pathlib import Path

OUT = Path(__file__).parent / "sample_export.txt"

# Sixteen weeks spanning the 2025/2026 year boundary, chronological.
WEEK_HEADERS = ([f"Sale {w} 2025" for w in range(45, 53)]
                + [f"Sale {w} 2026" for w in range(1, 9)])

# 19 metadata columns + 16 week columns + 8 trailing = 43 columns.
HEADERS = (["Item No.", "Description", "Vendor", "Brand", "Item Group",
            "Item Category Code", "Unit of Measure", "Country of Origin",
            "Created Date", "Blocked", "Show on Web",
            "Phys. inventory in total", "Phys. inv. <=30 days",
            "Available inventory", "Neg. adj. (qty.)", "Qty. on Salesorder",
            "Qty. on Purch.Order", "Discontinued", "Old ABC"]
           + WEEK_HEADERS
           + ["Cost price", "Stock Value", "Reorder point", "Reorder qty.",
              "Lead time", "Campaign", "BOM", "Requisition method"])


def euro_int(n: int) -> str:
    """1234567 -> '1.234.567' (negative numbers keep their sign)."""
    return f"{n:,}".replace(",", ".")


def euro_dec(x: float) -> str:
    """1086.15 -> '1.086,15'."""
    return f"{x:,.2f}".replace(",", "@").replace(".", ",").replace("@", ".")


def sku(item_no, desc, weeks, *, vendor="Generic Parts Co", brand="NoName",
        group="CABLES", blocked="No", web="Yes", phys=0, phys30=0,
        avail=None, negadj=0, on_so=0, on_po=0, cost=10.0, rop=0, roq=0,
        lead="14D", campaign="No", bom="No", req="Purchase"):
    assert len(weeks) == 16, item_no
    avail = phys if avail is None else avail
    stock_value = max(phys, 0) * cost
    return ([item_no, desc, vendor, brand, group, "PARTS", "PCS", "CN",
             "01-01-24", blocked, web, euro_int(phys), euro_int(phys30),
             euro_int(avail), euro_int(negadj), euro_int(on_so),
             euro_int(on_po), "No", ""]
            + [euro_int(w) for w in weeks]
            + [euro_dec(cost), euro_dec(stock_value), euro_int(rop),
               euro_int(roq), lead, campaign, bom, req])


Z16 = [0] * 16
ROWS = [
    # --- headline patterns ---------------------------------------------------
    sku("EET-1001", "HDMI cable 2m premium", [98, 102, 100, 95, 105, 99, 101,
        103, 97, 100, 104, 96, 102, 98, 100, 101], brand="LinkMaster",
        cost=55.0, phys=900, phys30=400, on_po=200, on_so=100,
        rop=300, roq=200),                                   # smooth A, adequate
    sku("EET-1002", "USB-C dock 90W", [70, 68, 72, 71, 69, 70, 73, 67, 70,
        71, 69, 72, 70, 68, 71, 70], brand="DockIt", cost=80.0, phys=50,
        rop=150, roq=100),                                   # smooth, CRITICAL
    sku("EET-1003", "Laptop PSU 65W", [70, 71, 69, 70, 72, 68, 70, 71, 69,
        70, 71, 69, 70, 72, 68, 70], brand="PowerOn", cost=30.0, phys=200,
        on_po=100, rop=140, roq=140),                        # smooth, SOON
    sku("EET-1004", "Server fan 80mm", [5, 60, 8, 55, 4, 70, 6, 50, 9, 65,
        5, 58, 7, 62, 6, 54], brand="CoolAir", cost=25.0, phys=600,
        rop=180, roq=120),                                   # erratic
    sku("EET-1005", "RAID controller cable", [0, 0, 12, 0, 0, 14, 0, 0, 11,
        0, 0, 13, 0, 12, 0, 0], brand="StoreFast", cost=40.0, phys=60,
        rop=20, roq=15),                                     # intermittent
    sku("EET-1006", "SCSI terminator", [0, 0, 0, 9, 0, 0, 0, 8, 0, 0, 0, 0,
        10, 0, 0, 7], brand="StoreFast", cost=15.0, phys=25,
        rop=10, roq=10),                                     # intermittent, low conf
    sku("EET-1007", "Rack PDU 32A", [0, 0, 480, 0, 0, 0, 6, 0, 0, 0, 5, 0,
        0, 0, 0, 8], brand="PowerOn", cost=320.0, phys=120,
        rop=40, roq=40),                                     # lumpy A -> review
    sku("EET-1008", "Bezel clip legacy server", [0, 0, 0, 0, 3, 0, 0, 0, 0,
        0, 0, 4, 0, 0, 0, 0], cost=2.5, phys=30, rop=0, roq=0),  # lumpy C
    # --- trends ---------------------------------------------------------------
    sku("EET-1009", "WiFi 7 access point NEW", [0, 0, 0, 0, 0, 0, 0, 0, 0,
        15, 22, 28, 35, 42, 50, 55], brand="NetWave", cost=120.0, phys=40,
        on_so=40, on_po=100),                                # NPI / new_item
    sku("EET-1010", "DDR3 module 8GB EOL", [40, 38, 42, 35, 30, 25, 18, 10,
        0, 0, 0, 0, 0, 0, 0, 0], brand="MemPro", cost=22.0, phys=150,
        rop=80, roq=60),                                     # end_of_life
    sku("EET-1011", "USB-C cable 1m", [30, 32, 31, 35, 38, 40, 44, 47, 50,
        54, 57, 60, 64, 68, 72, 75], brand="LinkMaster", cost=12.0,
        phys=500, rop=150, roq=100),                         # rising
    sku("EET-1012", "VGA adapter", [60, 58, 55, 52, 50, 47, 45, 42, 38, 35,
        32, 30, 28, 25, 22, 20], brand="LinkMaster", cost=8.0, phys=400,
        rop=120, roq=80),                                    # declining
    # --- stinkers ---------------------------------------------------------------
    sku("EET-1013", "Token ring card ISA", Z16, cost=45.0, phys=80,
        rop=0, roq=0),                                       # DEAD stock
    sku("EET-1014", "Parallel printer cable", [2, 1, 2, 1, 2, 2, 1, 2, 1, 2,
        2, 1, 2, 1, 2, 2], cost=4.0, phys=900, rop=10,
        roq=10),                                             # EXCESS (>180d)
    sku("EET-1015", "Zip drive 100MB", Z16, cost=30.0, phys=0, rop=25,
        roq=10),                                             # GHOST ROP
    sku("EET-1016", "NVMe SSD 1TB", [25, 28, 22, 26, 24, 27, 25, 23, 26, 24,
        25, 27, 23, 26, 25, 24], brand="StoreFast", cost=95.0, phys=0,
        on_po=0, rop=60, roq=50),                            # STOCKOUT
    # --- data problems -----------------------------------------------------------
    sku("EET-1017", "Patch panel 24p", [12, 11, 13, 12, 10, 12, 13, 11, 12,
        12, 11, 13, 12, 11, 12, 12], brand="NetWave", cost=35.0, phys=-5,
        avail=-5, rop=30, roq=25),                           # negative inventory
    sku("EET-1018", "Cable tie bag 100pcs", [80, 82, 78, 85, 80, 79, 83, 81,
        80, 82, 78, 84, 80, 81, 79, 82], cost=0.0, phys=600, rop=160,
        roq=160),                                            # zero cost price
    sku("EET-1019", "Recalled PSU model X", [20, 22, 18, 21, 19, 20, 22, 18,
        20, 21, 19, 20, 22, 18, 20, 21], blocked="Yes", cost=28.0, phys=100,
        rop=40, roq=40),                                     # blocked
    sku("EET-1020", "Internal assembly bracket", [15, 14, 16, 15, 13, 15,
        16, 14, 15, 15, 14, 16, 15, 14, 15, 15], web="No", cost=6.0,
        phys=120, rop=30, roq=30),                           # not on web
    sku("EET-1021", "Console cable Cisco", [10, 9, 11, 10, 8, 10, 11, 9, 10,
        10, 9, 11, 10, 9, 10, 10], brand="NetWave", cost=9.0, phys=300,
        rop=500, roq=400),                                   # ROP WRONG (ERP 500)
    sku("EET-1022", "Keystone jack Cat6", [20, 22, 19, 21, 200, 20, 22, 21,
        19, 20, 22, 18, 21, 20, 19, 21], brand="NetWave", cost=3.5,
        phys=250, rop=60, roq=50),                           # outlier spike week
    # --- lead-time zoo -------------------------------------------------------------
    sku("EET-1023", "Mainboard tray OEM", [8, 9, 7, 8, 9, 8, 7, 9, 8, 8, 9,
        7, 8, 9, 8, 8], lead="900D", cost=18.0, phys=100, rop=20,
        roq=20),                                             # garbage lead time
    sku("EET-1024", "Slot bracket low profile", [14, 15, 13, 14, 15, 14, 13,
        15, 14, 14, 15, 13, 14, 15, 14, 14], lead="U", cost=2.0, phys=150,
        rop=30, roq=30),                                     # unknown lead time
    sku("EET-1025", "Industrial PSU 48V", [6, 7, 5, 6, 7, 6, 5, 7, 6, 6, 7,
        5, 6, 7, 6, 6], lead="2M", cost=140.0, phys=120, rop=15,
        roq=15),                                             # 2M = 60 days
    sku("EET-1026", "UniFi switch 24p", [18, 19, 17, 18, 20, 18, 17, 19, 18,
        18, 19, 17, 18, 20, 17, 18], brand="Ubiquiti", vendor="Ubiquiti BV",
        lead="45D", cost=210.0, phys=160, rop=60, roq=40),   # brand override 14d
    sku("EET-1027", "OEM heatsink LGA1700", [24, 25, 23, 24, 26, 24, 23, 25,
        24, 24, 25, 23, 24, 26, 23, 24], vendor="China sea",
        lead="30D", cost=11.0, phys=300, rop=80, roq=60),    # vendor override 60d
    # --- formatting stress ------------------------------------------------------------
    sku("EET-1028", "Bulk zip ties pallet", [1250, 1180, 1320, 1275, 1190,
        1305, 1260, 1220, 1290, 1240, 1310, 1185, 1265, 1230, 1295, 1250],
        cost=0.85, phys=2424, phys30=1100, on_so=1500, on_po=5000,
        rop=3500, roq=2500),                                 # dot-thousands qtys
    sku("EET-1030", "Fiber pigtail LC/UPC", [0, 0, 0, 6, 0, 0, 0, 0, 0, 0,
        5, 0, 0, 0, 0, 0], brand="NetWave", cost=5.5, phys=12, rop=0,
        roq=0),                                              # 2 active weeks -> no_stock
    sku("EET-1029", "Kabelrulle 50m blå æøå",
        [11, 12, 10, 11, 13, 11, 10, 12, 11, 11, 12, 10, 11, 13, 10, 11],
        vendor="Københavns Kabler ApS", brand="DanCable", cost=65.0,
        phys=90, rop=25, roq=20),                            # Danish Latin-1 chars
]

# --- filler portfolio so the ABC Pareto has a realistic tail ------------------
FILLERS = [
    ("EET-2%03d" % i, level, cost)
    for i, (level, cost) in enumerate([
        (45, 60.0), (40, 45.0), (35, 38.0), (30, 30.0), (28, 24.0),
        (25, 18.0), (22, 15.0), (20, 12.0), (18, 9.0), (15, 7.5),
        (12, 6.0), (10, 5.0), (9, 4.0), (8, 3.5), (7, 3.0),
        (6, 2.5), (5, 2.0), (4, 1.8), (3, 1.5), (2, 1.2),
    ], start=1)
]
for item_no, level, cost in FILLERS:
    weeks = [max(0, level + ((i * 7) % 5) - 2) for i in range(16)]
    ROWS.append(sku(item_no, f"Spare part tier {level}", weeks,
                    cost=cost, phys=level * 8, rop=level * 3, roq=level * 2))

# Duplicate Item No. — must be ignored (first occurrence wins).
ROWS.append(sku("EET-1001", "HDMI cable 2m premium DUPLICATE",
                [1] * 16, cost=55.0, phys=10))

assert len(ROWS) == 50 + 1, len(ROWS)  # 50 unique SKUs + 1 duplicate row


def main() -> None:
    lines = [";".join(HEADERS)]
    for row in ROWS:
        assert len(row) == len(HEADERS) == 43, (row[0], len(row))
        lines.append(";".join(str(v) for v in row))
    OUT.write_bytes("\r\n".join(lines).encode("latin-1"))
    print(f"Wrote {OUT} ({len(ROWS)} data rows, {len(HEADERS)} columns, "
          f"Latin-1).")


if __name__ == "__main__":
    main()
