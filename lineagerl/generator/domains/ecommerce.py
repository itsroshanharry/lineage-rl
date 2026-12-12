"""E-commerce template: web + store orders, items, products, SCD customers, FX rates.

Structure (SQL) depends only on `structure_rng`; data depends only on `data_rng`. Every
constant that appears in SQL (cutoff dates, timezone offset, status codes) is drawn from fixed
domain lists that the data generator always populates, so any data seed exercises every branch.
"""
from __future__ import annotations

import datetime as dt
import random
from decimal import Decimal

from lineagerl.generator.builders import E, ProjectSpec, SchemaTest, SingularTest, site
from lineagerl.generator.ir import Seed, ref

DOMAIN = "ecommerce"
REGIONS = ["NA", "EU", "APAC", "LATAM"]
SEGMENTS = ["consumer", "smb", "enterprise"]
CATEGORIES = ["books", "electronics", "garden", "toys", "grocery"]
CURRENCIES = ["USD", "EUR", "GBP"]
STATUS_CODES = {1: "pending", 2: "shipped", 3: "completed", 4: "cancelled"}
# SQL constants come from these lists; the data generator populates all of them.
CUTOFFS = ["2024-03-01", "2024-04-01", "2024-05-01", "2024-06-01", "2024-07-01"]
TZ_OFFSETS = [5, 6, 7, 8]  # business day = UTC minus N hours
YEAR_START, YEAR_END = dt.date(2024, 1, 1), dt.date(2024, 12, 31)
MIGRATION_DATE = dt.date(2024, 4, 15)  # store system migrated to numeric status codes


# ====================================================================== data
def make_data(rng: random.Random, shift: dict | None = None) -> dict[str, list[dict]]:
    """Seed rows. `shift` injects a *real* business change (false-alarm tasks), e.g.
    {"region": "APAC", "after": "2024-07-01", "drop": 0.12}: that share of the region's orders
    placed after the date never happened (they are absent from the source)."""
    customers, products, orders, items, fx = [], [], [], [], []
    n_cust = rng.randint(60, 90)
    cust_region = {}
    for cid in range(1, n_cust + 1):
        seg = rng.choice(SEGMENTS)
        signup = YEAR_START - dt.timedelta(days=rng.randint(0, 700))
        region = rng.choice(REGIONS)
        cust_region[cid] = region
        name = f"Customer {cid:03d}"
        if rng.random() < 0.25:  # SCD2 history: an older, non-current row
            customers.append(dict(customer_id=cid, customer_name=name, region=rng.choice(REGIONS),
                                  segment=seg, signup_date=signup.isoformat(), is_current="false",
                                  valid_from=(signup).isoformat()))
        customers.append(dict(customer_id=cid, customer_name=f" {name} " if rng.random() < 0.2 else name,
                              region=None if rng.random() < 0.08 else region,
                              segment=seg.upper() if rng.random() < 0.3 else seg,
                              signup_date=signup.isoformat(), is_current="true",
                              valid_from=(signup + dt.timedelta(days=rng.randint(1, 300))).isoformat()))
    n_prod = rng.randint(20, 35)
    for pid in range(1, n_prod + 1):
        cost = Decimal(rng.randint(200, 6000)) / 100 + Decimal(rng.randint(1, 49)) / 10000
        products.append(dict(product_id=pid, product_name=f"Product {pid:02d}", category=rng.choice(CATEGORIES),
                             unit_cost=f"{cost:.4f}"))
    rates = {"USD": "1.000000", "EUR": f"{1.05 + rng.random() * 0.1:.6f}", "GBP": f"{1.20 + rng.random() * 0.1:.6f}"}
    fx = [dict(currency=c, rate_to_usd=r) for c, r in rates.items()]

    # Dates that SQL constants may reference must be populated (boundary rows).
    boundary = [dt.date.fromisoformat(c) for c in CUTOFFS] + [YEAR_START, YEAR_END]
    n_ord = rng.randint(320, 450)
    iid = 5000
    loaded = dt.datetime(2025, 1, 2, 3, 0, 0)
    oid = 0
    while oid < n_ord:
        oid += 1
        if rng.random() < 0.12:
            day = rng.choice(boundary)
        else:
            day = YEAR_START + dt.timedelta(days=rng.randint(0, 365))
        # Local business-day timestamps; a share fall just after UTC midnight (the tz trap).
        if rng.random() < 0.3:
            ts = dt.datetime.combine(day, dt.time()) + dt.timedelta(hours=rng.choice(TZ_OFFSETS) - 1,
                                                                    minutes=rng.randint(0, 59))
        else:
            ts = dt.datetime.combine(day, dt.time()) + dt.timedelta(hours=rng.randint(9, 20), minutes=rng.randint(0, 59))
        cid = rng.randint(1, n_cust)
        if shift and cust_region[cid] == shift["region"] and day >= dt.date.fromisoformat(shift["after"]) \
                and rng.random() < shift["drop"]:
            continue  # the order never happened: a real change in the source data
        channel = rng.choice(["web", "store"])
        status = rng.choices(list(STATUS_CODES.values()), [1, 2, 6, 1])[0]
        legacy = day < dt.date(2024, 2, 15) and rng.random() < 0.7  # migrated from the old system
        shipped = ts + dt.timedelta(days=rng.randint(1, 15), hours=rng.randint(0, 23)) if status in ("shipped", "completed") else None
        row = dict(order_id=oid, customer_id=cid, channel=channel,
                   ordered_at=None if legacy else ts.isoformat(sep=" "),
                   legacy_order_date=day.isoformat() if legacy else None,
                   shipped_at=shipped.isoformat(sep=" ") if shipped else None,
                   currency=rng.choices(CURRENCIES, [6, 3, 2])[0],
                   status=None, status_code=None)
        if channel == "store" and day >= MIGRATION_DATE:
            row["status_code"] = {v: k for k, v in STATUS_CODES.items()}[status]
        else:
            row["status"] = status.upper() if channel == "store" else status
        orders.append(row)
        for _ in range(rng.randint(1, 4)):
            iid += 1
            price = Decimal(rng.randint(300, 9000)) / 100 + Decimal(rng.randint(1, 49)) / 10000
            item = dict(item_id=iid, order_id=oid, product_id=rng.randint(1, n_prod), quantity=rng.randint(1, 5),
                        unit_price=f"{price:.4f}", discount=rng.choice([None, None, "0.05", "0.10", "0.15", "0.20"]),
                        is_gift="true" if rng.random() < 0.08 else "false",
                        loaded_at=(loaded + dt.timedelta(minutes=rng.randint(0, 600))).isoformat(sep=" "))
            items.append(item)
            if rng.random() < 0.1:  # re-sent batch: a later, corrected copy of the same item
                dup = dict(item, quantity=max(1, item["quantity"] + rng.choice([-1, 1])),
                           loaded_at=(loaded + dt.timedelta(days=1, minutes=rng.randint(0, 600))).isoformat(sep=" "))
                items.append(dup)
    rng.shuffle(items)
    return dict(raw_customers=customers, raw_products=products, raw_orders=orders, raw_order_items=items,
                raw_fx_rates=fx)


SEEDS = [
    Seed("raw_customers", [("customer_id", "integer"), ("customer_name", "varchar"), ("region", "varchar"),
                           ("segment", "varchar"), ("signup_date", "date"), ("is_current", "boolean"),
                           ("valid_from", "date")]),
    Seed("raw_products", [("product_id", "integer"), ("product_name", "varchar"), ("category", "varchar"),
                          ("unit_cost", "decimal(10,4)")]),
    Seed("raw_orders", [("order_id", "integer"), ("customer_id", "integer"), ("channel", "varchar"),
                        ("ordered_at", "timestamp"), ("legacy_order_date", "date"), ("shipped_at", "timestamp"),
                        ("currency", "varchar"), ("status", "varchar"), ("status_code", "integer")]),
    Seed("raw_order_items", [("item_id", "integer"), ("order_id", "integer"), ("product_id", "integer"),
                             ("quantity", "integer"), ("unit_price", "decimal(10,4)"), ("discount", "decimal(4,2)"),
                             ("is_gift", "boolean"), ("loaded_at", "timestamp")]),
    Seed("raw_fx_rates", [("currency", "varchar"), ("rate_to_usd", "decimal(10,6)")]),
]


# ====================================================================== structure
def build_core(rng: random.Random) -> ProjectSpec:
    """The hand-shaped story core (about 18 models). The filler grows it to `n_models`."""
    p = ProjectSpec(name="shop", domain=DOMAIN)
    for s in SEEDS:
        p.seeds[s.name] = s
    cutoff = rng.choice(CUTOFFS)
    tz = rng.choice(TZ_OFFSETS)

    # ---------------- staging
    p.select("stg_customers", "staging", "raw_customers", [
        E("customer_id", kind="int", role="pk:customer"),
        E("customer_name", "trim(customer_name)", "str", deps=["customer_name"]),
        E("region", "coalesce(region, 'UNKNOWN')", "str", "cat:region", ["region"],
          [site("dropped_coalesce", "coalesce(region, 'UNKNOWN')", "region", "unknown region becomes NULL")]),
        E("segment", "lower(segment)", "str", "cat:segment", ["segment"]),
        E("signup_date", kind="date", role="date"),
    ], where="is_current",
        where_sites=[site("fanout_double_count", "where is_current\n", "", "SCD history rows kept: customers duplicate")],
        description="Current customer records (one row per customer).")
    p.select("stg_products", "staging", "raw_products", [
        E("product_id", kind="int", role="pk:product"),
        E("product_name", kind="str"),
        E("category", kind="str", role="cat:category"),
        E("unit_cost", "cast(unit_cost as decimal(10, 2))", "dec", "money", ["unit_cost"],
          [site("truncating_cast", "cast(unit_cost as decimal(10, 2))",
                "cast(cast(unit_cost as integer) as decimal(10, 2))", "cost rounded to whole units")]),
    ])
    order_date_sql = f"coalesce(cast(ordered_at - interval {tz} hour as date), legacy_order_date)"
    common = lambda status_expr, status_sites: [  # noqa: E731
        E("order_id", kind="int", role="pk:order"),
        E("customer_id", kind="int", role="fk:customer"),
        E("order_date", order_date_sql, "date", "date", ["ordered_at", "legacy_order_date"],
          [site("timezone_date_boundary", f"ordered_at - interval {tz} hour", "ordered_at",
                "business date taken in UTC instead of local time"),
           site("wrong_fallback_after_rename", "legacy_order_date)", "cast(shipped_at as date))",
                "legacy rows fall back to the ship date")]),
        E("currency", kind="str", role="cat:currency"),
        E("status", status_expr, "str", "cat:status", ["status", "status_code"] if "status_code" in status_expr else ["status"],
          status_sites),
    ]
    p.select("stg_web_orders", "staging", "raw_orders", common("status", []) + [E("channel", "'web'", "str", "cat:channel")],
             where="channel = 'web'")
    code_case = "case status_code " + " ".join(f"when {k} then '{v}'" for k, v in STATUS_CODES.items()) + " end"
    store_status = f"coalesce(lower(status), {code_case})"
    p.select("stg_store_orders", "staging", "raw_orders",
             common(store_status, [site("schema_change_mishandled", store_status, "lower(status)",
                                        "new numeric status codes ignored after the store migration")])
             + [E("channel", "'store'", "str", "cat:channel")], where="channel = 'store'")
    p.dedup("stg_order_items_latest", "staging", "raw_order_items", ["item_id"], "loaded_at desc",
            sites=[site("dedup_wrong_key", "partition by item_id", "partition by order_id",
                        "dedup keeps one item per order")],
            description="Latest copy of each order item (the feed re-sends corrected batches).")
    p.select("stg_order_items", "staging", "stg_order_items_latest", [
        E("item_id", kind="int", role="pk:item"),
        E("order_id", kind="int", role="fk:order"),
        E("product_id", kind="int", role="fk:product"),
        E("quantity", kind="int", role="qty"),
        E("unit_price", "cast(unit_price as decimal(10, 2))", "dec", "money", ["unit_price"],
          [site("truncating_cast", "cast(unit_price as decimal(10, 2))",
                "cast(cast(unit_price as integer) as decimal(10, 2))", "price rounded to whole units")]),
        E("discount_rate", "coalesce(discount, 0)", "dec", "rate", ["discount"],
          [site("dropped_coalesce", "coalesce(discount, 0)", "discount", "missing discount makes revenue NULL")]),
        E("is_gift", kind="bool", role="flag"),
    ])
    p.select("stg_fx_rates", "staging", "raw_fx_rates", [
        E("currency", kind="str", role="pk:currency"),
        E("rate_to_usd", kind="dec", role="rate"),
    ])

    # ---------------- intermediate
    ocols = ["order_id", "customer_id", "order_date", "currency", "status", "channel"]
    p.union("int_orders", "intermediate", ["stg_web_orders", "stg_store_orders"], ocols,
            description="All orders, both channels.")
    p.select("int_orders_completed", "intermediate", "int_orders", [E(c, kind=p.models["int_orders"].col(c).kind,
                                                                     role=p.models["int_orders"].col(c).role)
                                                                   for c in ocols],
             where=f"status in ('completed', 'shipped')\n  and order_date >= date '{cutoff}'",
             where_sites=[site("off_by_one_filter", f"order_date >= date '{cutoff}'", f"order_date > date '{cutoff}'",
                               "orders on the cutoff day dropped")],
             description=f"Completed or shipped orders in the reporting window (from {cutoff}).")
    p.join("int_order_items_enriched", "intermediate", ("stg_order_items", "i"), ("stg_products", "p"),
           [("product_id", "product_id")], [
               E("item_id", "i.item_id", "int", "pk:item", [("i", "item_id")]),
               E("order_id", "i.order_id", "int", "fk:order", [("i", "order_id")]),
               E("product_id", "i.product_id", "int", "fk:product", [("i", "product_id")]),
               E("category", "p.category", "str", "cat:category", [("p", "category")]),
               E("quantity", "i.quantity", "int", "qty", [("i", "quantity")]),
               E("line_revenue",
                 "case when i.is_gift then 0 else cast(i.quantity * i.unit_price * (1 - i.discount_rate) as decimal(12, 2)) end",
                 "dec", "money", [("i", "is_gift"), ("i", "quantity"), ("i", "unit_price"), ("i", "discount_rate")],
                 [site("reversed_case_branch",
                       "case when i.is_gift then 0 else cast(i.quantity * i.unit_price * (1 - i.discount_rate) as decimal(12, 2)) end",
                       "case when i.is_gift then cast(i.quantity * i.unit_price * (1 - i.discount_rate) as decimal(12, 2)) else 0 end",
                       "gift lines billed, paid lines zeroed")]),
               E("line_cost", "cast(i.quantity * p.unit_cost as decimal(12, 2))", "dec", "money",
                 [("i", "quantity"), ("p", "unit_cost")]),
           ], sites=[site("wrong_join_key", "on i.product_id = p.product_id", "on i.order_id = p.product_id",
                          "items joined to products on the order id")],
           description="Order items with product attributes and line amounts (local currency).")
    p.aggregate("int_order_item_totals", "intermediate", "int_order_items_enriched", ["order_id"], [
        E("revenue_local", "sum(line_revenue)", "dec", "money", ["line_revenue"]),
        E("cost_local", "sum(line_cost)", "dec", "money", ["line_cost"]),
        E("units", "sum(quantity)", "int", "qty", ["quantity"]),
    ], sites=[site("wrong_aggregation_grain", "group by order_id", "group by order_id, category",
                   "one row per order and category, so orders fan out downstream")])
    p.join("int_order_totals", "intermediate", ("int_orders_completed", "o"), ("int_order_item_totals", "t"),
           [("order_id", "order_id")], [
               E("order_id", "o.order_id", "int", "pk:order", [("o", "order_id")]),
               E("customer_id", "o.customer_id", "int", "fk:customer", [("o", "customer_id")]),
               E("order_date", "o.order_date", "date", "date", [("o", "order_date")]),
               E("channel", "o.channel", "str", "cat:channel", [("o", "channel")]),
               E("units", "t.units", "int", "qty", [("t", "units")]),
               E("revenue_local", "t.revenue_local", "dec", "money", [("t", "revenue_local")]),
               E("cost_local", "t.cost_local", "dec", "money", [("t", "cost_local")]),
               E("currency", "o.currency", "str", "cat:currency", [("o", "currency")]),
           ])
    p.join("int_order_totals_usd", "intermediate", ("int_order_totals", "o"), ("stg_fx_rates", "fx"),
           [("currency", "currency")], [
               E("order_id", "o.order_id", "int", "pk:order", [("o", "order_id")]),
               E("customer_id", "o.customer_id", "int", "fk:customer", [("o", "customer_id")]),
               E("order_date", "o.order_date", "date", "date", [("o", "order_date")]),
               E("channel", "o.channel", "str", "cat:channel", [("o", "channel")]),
               E("units", "o.units", "int", "qty", [("o", "units")]),
               E("revenue", "cast(o.revenue_local * fx.rate_to_usd as decimal(14, 2))", "dec", "money",
                 [("o", "revenue_local"), ("fx", "rate_to_usd")],
                 [site("unit_currency_mixup", "o.revenue_local * fx.rate_to_usd", "o.revenue_local / fx.rate_to_usd",
                       "FX rate applied in the wrong direction")]),
               E("cost", "cast(o.cost_local * fx.rate_to_usd as decimal(14, 2))", "dec", "money",
                 [("o", "cost_local"), ("fx", "rate_to_usd")]),
           ], description="Order totals converted to USD.")
    p.join("int_customer_orders", "intermediate", ("int_order_totals_usd", "o"), ("stg_customers", "c"),
           [("customer_id", "customer_id")], [
               E("order_id", "o.order_id", "int", "fk:order", [("o", "order_id")]),
               E("customer_id", "o.customer_id", "int", "fk:customer", [("o", "customer_id")]),
               E("customer_name", "c.customer_name", "str", "", [("c", "customer_name")]),
               E("region", "c.region", "str", "cat:region", [("c", "region")]),
               E("segment", "c.segment", "str", "cat:segment", [("c", "segment")]),
               E("order_date", "o.order_date", "date", "date", [("o", "order_date")]),
               E("channel", "o.channel", "str", "cat:channel", [("o", "channel")]),
               E("revenue", "o.revenue", "dec", "money", [("o", "revenue")]),
               E("cost", "o.cost", "dec", "money", [("o", "cost")]),
           ], sites=[site("wrong_join_key", "on o.customer_id = c.customer_id", "on o.order_id = c.customer_id",
                          "orders joined to customers on the order id")])
    p.join("int_product_sales", "intermediate", ("int_order_items_enriched", "i"), ("int_orders_completed", "o"),
           [("order_id", "order_id")], [
               E("category", "i.category", "str", "cat:category", [("i", "category")]),
               E("order_month", "cast(date_trunc('month', o.order_date) as date)", "date", "date", [("o", "order_date")]),
               E("product_id", "i.product_id", "int", "fk:product", [("i", "product_id")]),
               E("quantity", "i.quantity", "int", "qty", [("i", "quantity")]),
               E("line_revenue", "i.line_revenue", "dec", "money", [("i", "line_revenue")]),
           ])

    # ---------------- marts
    p.aggregate("revenue_by_region", "marts", "int_customer_orders", ["region"], [
        E("n_orders", "count(distinct order_id)", "int", "count", ["order_id"]),
        E("total_revenue", "sum(revenue)", "dec", "money", ["revenue"]),
        E("total_cost", "sum(cost)", "dec", "money", ["cost"]),
        E("gross_margin", "sum(revenue) - sum(cost)", "dec", "money", ["revenue", "cost"]),
    ])
    p.aggregate("category_monthly", "marts", "int_product_sales", ["category", "order_month"], [
        E("units", "sum(quantity)", "int", "qty", ["quantity"]),
        E("revenue_local", "sum(line_revenue)", "dec", "money", ["line_revenue"]),
    ])
    p.aggregate("customer_ltv", "marts", "int_customer_orders", ["customer_id", "customer_name", "segment", "region"], [
        E("n_orders", "count(*)", "int", "count", []),
        E("lifetime_revenue", "sum(revenue)", "dec", "money", ["revenue"]),
        E("first_order_date", "min(order_date)", "date", "date", ["order_date"]),
    ])
    p.aggregate("segment_summary", "marts", "customer_ltv", ["segment"], [
        E("n_customers", "count(*)", "int", "count", []),
        E("segment_revenue", "sum(lifetime_revenue)", "dec", "money", ["lifetime_revenue"]),
        E("avg_ltv", "cast(avg(lifetime_revenue) as decimal(14, 2))", "dec", "money", ["lifetime_revenue"]),
    ])
    p.aggregate("channel_daily", "marts", "int_order_totals_usd", ["channel", "order_date"], [
        E("n_orders", "count(*)", "int", "count", []),
        E("units", "sum(units)", "int", "qty", ["units"]),
        E("revenue", "sum(revenue)", "dec", "money", ["revenue"]),
    ])

    p.aggregate("int_customer_first_orders", "intermediate", "int_orders", ["customer_id"], [
        E("first_order_date", "min(order_date)", "date", "date", ["order_date"]),
        E("n_orders_all_time", "count(*)", "int", "count", []),
    ], where="status != 'cancelled'", description="Acquisition date per customer, all history (no reporting cutoff).")
    p.select("int_customer_cohorts", "intermediate", "int_customer_first_orders", [
        E("customer_id", kind="int", role="pk:customer"),
        E("cohort_month", "cast(date_trunc('month', first_order_date) as date)", "date", "date", ["first_order_date"]),
        E("n_orders_all_time", kind="int", role="count"),
    ])
    p.aggregate("acquisition_cohorts", "marts", "int_customer_cohorts", ["cohort_month"], [
        E("n_customers", "count(*)", "int", "count", []),
        E("n_orders_all_time", "sum(n_orders_all_time)", "int", "count", ["n_orders_all_time"]),
    ])

    # ---------------- tests (data-independent)
    T = p.schema_tests
    T += [SchemaTest("revenue_by_region", "region", "not_null"), SchemaTest("revenue_by_region", "region", "unique"),
          SchemaTest("revenue_by_region", "region", "accepted_values", REGIONS + ["UNKNOWN"]),
          SchemaTest("revenue_by_region", "total_revenue", "not_null"),
          SchemaTest("category_monthly", "category", "accepted_values", CATEGORIES),
          SchemaTest("category_monthly", "revenue_local", "not_null"),
          SchemaTest("customer_ltv", "customer_id", "unique"), SchemaTest("customer_ltv", "customer_id", "not_null"),
          SchemaTest("customer_ltv", "segment", "accepted_values", SEGMENTS),
          SchemaTest("segment_summary", "segment", "unique"),
          SchemaTest("channel_daily", "channel", "accepted_values", ["web", "store"]),
          SchemaTest("channel_daily", "order_date", "not_null"),
          SchemaTest("int_order_totals", "order_id", "unique"),
          SchemaTest("int_orders", "status", "not_null"),
          SchemaTest("stg_order_items", "item_id", "unique")]
    p.singular_tests.append(SingularTest(
        "assert_region_revenue_matches_orders",
        f"-- every completed order's USD revenue must land in exactly one region\n"
        f"select 1\nfrom (select sum(total_revenue) as a from {ref('revenue_by_region')}) as r,\n"
        f"     (select sum(revenue) as b from {ref('int_order_totals_usd')}) as o\n"
        f"where abs(coalesce(r.a, 0) - coalesce(o.b, 0)) > 0.01\n"))
    p.singular_tests.append(SingularTest(
        "assert_units_reconcile",
        f"-- units by category must equal units on completed orders\n"
        f"select 1\nfrom (select sum(units) as a from {ref('category_monthly')}) as c,\n"
        f"     (select sum(units) as b from {ref('int_order_totals')}) as o\n"
        f"where coalesce(c.a, 0) != coalesce(o.b, 0)\n"))
    return p


def make_shift(rng: random.Random) -> dict:
    """A real business change for false-alarm tasks: part of one region's orders after a date
    (always inside every reporting window) never happened."""
    return dict(region=rng.choice(REGIONS), after=rng.choice(["2024-07-01", "2024-08-01", "2024-09-01"]),
                drop=round(rng.uniform(0.15, 0.35), 2))


def filler_config(spec):
    """Anchors for the domain-agnostic filler (only those that survive pruning)."""
    from lineagerl.generator.filler import Anchor, Dim, FillerConfig
    anchors = [
        Anchor("int_order_totals_usd", "orders", "order_date",
               [Dim("customer_id", "stg_customers", "customer_id", ["region", "segment"])]),
        Anchor("int_customer_orders", "customer_orders", "order_date"),
        Anchor("int_order_items_enriched", "items", None,
               [Dim("order_id", "int_orders_completed", "order_id", ["channel"])]),
        Anchor("int_product_sales", "product_sales", "order_month"),
    ]
    return FillerConfig(anchors=[a for a in anchors if a.model in spec.models],
                        boundary_dates=CUTOFFS + [YEAR_START.isoformat()],
                        money_thresholds=[25, 50, 100, 250, 500], entity="customer_id")
