"""Generate realistic, deliberately *messy* sample data for the pipeline.

Writes
    mock_api/data/products.json         product catalog served by the mock API
    data/reference/customers.csv        customer master file
    data/incoming/sales_YYYY-MM-DD.csv  one daily point-of-sale export per day

Injected dirt (so the cleaning and data-quality steps have real work to do):
mixed date formats, "$1,234.50" prices, lowercase or padded currency codes,
discounts given as 15 instead of 0.15, duplicate lines, negative quantities,
unknown products, unknown currencies, blank rows, missing customers (guest
checkout), customers that are not in the master file, unparseable dates.

Usage
    python scripts/generate_data.py                 # last 7 days ending yesterday
    python scripts/generate_data.py --days 30 --end 2026-12-23 --orders-per-day 300
    python scripts/generate_data.py --day 2026-12-24  # just one new daily file
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRODUCTS_JSON = ROOT / "mock_api" / "data" / "products.json"
CUSTOMERS_CSV = ROOT / "data" / "reference" / "customers.csv"
INCOMING_DIR = ROOT / "data" / "incoming"

USD_RATES = {"USD": 1.0, "EUR": 0.92, "GBP": 0.79, "INR": 83.2, "JPY": 151.4}
CURRENCY_WEIGHTS = {"USD": 55, "EUR": 20, "GBP": 10, "INR": 12, "JPY": 3}

CATALOG = {
    "Electronics": (
        ["Voltix", "Nimbus", "Acme"],
        ["Headphones", "Charger", "Speaker", "Smartwatch", "Keyboard"],
        (15, 400),
    ),
    "Home & Kitchen": (["Hearthly", "CasaPro"], ["Blender", "Kettle", "Pan Set", "Knife Block", "Toaster"], (12, 180)),
    "Sports": (["Stride", "Peakline"], ["Yoga Mat", "Dumbbell", "Running Shoes", "Water Bottle"], (8, 150)),
    "Books": (["Inkwell", "Pagewise"], ["Novel", "Cookbook", "Field Guide", "Workbook"], (6, 45)),
    "Beauty": (["Lumen", "Verdant"], ["Serum", "Moisturizer", "Shampoo", "Lip Balm"], (5, 70)),
}
ADJECTIVES = ["Classic", "Pro", "Lite", "Ultra", "Eco", "Max", "Mini", "Prime"]
FIRST = [
    "Aarav",
    "Maya",
    "Liam",
    "Sofia",
    "Noah",
    "Priya",
    "Lucas",
    "Emma",
    "Ravi",
    "Chloe",
    "Omar",
    "Ana",
    "Kenji",
    "Zoe",
]
LAST = ["Sharma", "Smith", "Garcia", "Müller", "Patel", "Brown", "Rossi", "Khan", "Dubois", "Tanaka", "Silva", "Lee"]
# Deliberately inconsistent spellings of the same countries.
COUNTRIES = [
    "US",
    "usa",
    "United States",
    "U.S.",
    "UK",
    "united kingdom",
    "GB",
    "India",
    "IN",
    "india ",
    "Germany",
    "DE",
    "deutschland",
    "France",
    "fr",
    "Canada",
    "CA",
]
SEGMENTS = ["Consumer", "corporate", "Small Business", "consumer"]
STORES = ["S01", "S02", "S03", "WEB"]
PAYMENTS = ["card", "cash", "upi", "paypal", "wallet"]
SALES_HEADER = [
    "order_id",
    "line_no",
    "order_date",
    "customer_id",
    "product_id",
    "quantity",
    "unit_price",
    "currency",
    "discount_pct",
    "store_id",
    "payment_method",
]


def gen_products(rng: random.Random, n: int = 120) -> list[dict]:
    products = []
    categories = list(CATALOG)
    for i in range(n):
        cat = categories[i % len(categories)]
        brands, nouns, (lo, hi) = CATALOG[cat]
        products.append(
            {
                "id": f"P{1000 + i}",
                "name": f"{rng.choice(brands)} {rng.choice(ADJECTIVES)} {rng.choice(nouns)}",
                "category": cat if rng.random() > 0.1 else f"  {cat.lower()} ",  # messy category text
                "brand": rng.choice(brands),
                "price": round(rng.uniform(lo, hi), 2),
                "active": rng.random() > 0.08,
                "updated_at": datetime(2026, 1, 1).isoformat(),
            }
        )
    return products


def gen_customers(rng: random.Random, n: int = 400) -> list[dict]:
    rows = []
    for i in range(n):
        first, last = rng.choice(FIRST), rng.choice(LAST)
        email = f"{first}.{last}{i}@example.com"
        if rng.random() < 0.05:
            email = f"  {email.upper()} "
        if rng.random() < 0.01:
            email = "not-an-email"
        rows.append(
            {
                "customer_id": f"C{10000 + i}",
                "first_name": first if rng.random() > 0.05 else first.lower(),
                "last_name": last,
                "email": email,
                "country": rng.choice(COUNTRIES),
                "signup_date": (date(2023, 1, 1) + timedelta(days=rng.randint(0, 1000))).isoformat(),
                "segment": rng.choice(SEGMENTS),
            }
        )
    # Duplicate records for some customers with an updated segment: the last one wins.
    for row in rng.sample(rows, 10):
        rows.append({**row, "segment": "Corporate"})
    return rows


def fmt_date(rng: random.Random, d: date) -> str:
    r = rng.random()
    if r < 0.70:
        return d.isoformat()  # 2026-12-23
    if r < 0.85:
        return d.strftime("%m/%d/%Y")  # 12/23/2026
    if r < 0.95:
        return d.strftime("%Y/%m/%d")  # 2026/12/23
    return d.strftime("%d-%b-%Y")  # 23-Dec-2026


def gen_sales_day(
    rng: random.Random, day: date, products: list[dict], customer_ids: list[str], orders: int
) -> list[dict]:
    rows: list[dict] = []
    currencies, weights = zip(*CURRENCY_WEIGHTS.items(), strict=False)
    for o in range(orders):
        order_id = f"ORD-{day:%Y%m%d}-{o:05d}"
        currency = rng.choices(currencies, weights)[0]
        r = rng.random()
        if r < 0.03:
            customer = ""  # guest checkout
        elif r < 0.05:
            customer = f"C{90000 + rng.randint(0, 50)}"  # not (yet) in customer master
        else:
            customer = rng.choice(customer_ids)
        store, payment = rng.choice(STORES), rng.choice(PAYMENTS)
        order_date = fmt_date(rng, day)
        for line_no in range(1, rng.randint(1, 4) + 1):
            product = rng.choice(products)
            price = round(product["price"] * USD_RATES[currency] * rng.uniform(0.95, 1.05), 2)
            discount = rng.choice([0, 0, 0, 0.05, 0.1, 0.15, 0.2])
            row = {
                "order_id": order_id,
                "line_no": line_no,
                "order_date": order_date,
                "customer_id": customer,
                "product_id": product["id"],
                "quantity": rng.choice([1, 1, 1, 2, 2, 3, 5]),
                "unit_price": f"{price:.2f}",
                "currency": currency,
                "discount_pct": discount,
                "store_id": store,
                "payment_method": payment,
            }
            # ---- inject dirt ------------------------------------------------
            x = rng.random()
            if x < 0.03:
                row["unit_price"] = f"${price:,.2f}"
            elif x < 0.05:
                row["currency"] = f" {currency.lower()} "
            elif x < 0.08 and discount:
                row["discount_pct"] = int(discount * 100)  # 15 instead of 0.15
            elif x < 0.09:
                row["quantity"] = -row["quantity"]
            elif x < 0.10:
                row["product_id"] = "P9999"  # unknown product
            elif x < 0.103:
                row["currency"] = "XYZ"  # unknown currency
            elif x < 0.106:
                row["order_date"] = "not-a-date"
            rows.append(row)
            if rng.random() < 0.02:
                rows.append(dict(row))  # exact duplicate line
    if rows:
        for _ in range(max(1, len(rows) // 200)):
            rows.insert(rng.randrange(len(rows)), dict.fromkeys(SALES_HEADER, ""))  # blank rows
    return rows


def write_csv(path: Path, header: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=header)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--days", type=int, default=7, help="number of daily sales files")
    parser.add_argument(
        "--end",
        type=date.fromisoformat,
        default=date.today() - timedelta(days=1),
        help="last sales day (default: yesterday)",
    )
    parser.add_argument("--day", type=date.fromisoformat, help="generate only this one day's sales file")
    parser.add_argument("--orders-per-day", type=int, default=250)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    # Reference data is always generated from the same seed so it is stable across runs.
    products = gen_products(random.Random(args.seed))  # sample data, not crypto  # nosec B311
    customers = gen_customers(random.Random(args.seed + 1))  # sample data, not crypto  # nosec B311

    PRODUCTS_JSON.parent.mkdir(parents=True, exist_ok=True)
    PRODUCTS_JSON.write_text(json.dumps(products, indent=2), encoding="utf-8")
    write_csv(CUSTOMERS_CSV, list(customers[0]), customers)

    days = [args.day] if args.day else [args.end - timedelta(days=i) for i in reversed(range(args.days))]
    customer_ids = [c["customer_id"] for c in customers]
    for day in days:
        day_rng = random.Random(f"{args.seed}-{day.isoformat()}")  # sample data, not crypto  # nosec B311
        rows = gen_sales_day(day_rng, day, products, customer_ids, args.orders_per_day)
        write_csv(INCOMING_DIR / f"sales_{day.isoformat()}.csv", SALES_HEADER, rows)
        print(f"wrote {len(rows):>5} rows -> data/incoming/sales_{day.isoformat()}.csv")
    print(f"wrote {len(products)} products -> {PRODUCTS_JSON.relative_to(ROOT)}")
    print(f"wrote {len(customers)} customers -> {CUSTOMERS_CSV.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
