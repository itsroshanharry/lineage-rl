"""Logistics template (held out of the train split): shipper accounts (SCD), warehouses, shipments
(weight migrated from grams to kilograms, service column renamed), carrier tracking events (re-sent,
UTC timestamps), freight invoices (several per shipment, three currencies), FX rates.

Structure depends only on `structure_rng`; data only on `data_rng`.
"""
from __future__ import annotations

import datetime as dt
import random

from lineagerl.generator.builders import E, ProjectSpec, SchemaTest, SingularTest, site
from lineagerl.generator.ir import Seed, ref

DOMAIN = "logistics"
TIERS = ["enterprise", "midmarket", "smb"]
REGIONS = ["NA", "EU", "APAC", "LATAM"]
SERVICES = ["express", "standard", "economy"]
SLA_DAYS = {"express": 2, "standard": 5, "economy": 9}
CARRIERS = ["ups", "dhl", "fedex", "maersk"]
DEST = ["US", "CA", "DE", "FR", "NL", "SG", "JP", "BR", "MX"]
WAREHOUSES = [("ATL1", "Atlanta", "US"), ("DFW2", "Dallas", "US"), ("RTM1", "Rotterdam", "NL"),
              ("FRA3", "Frankfurt", "DE"), ("SIN1", "Singapore", "SG"), ("GRU1", "Sao Paulo", "BR")]
CURRENCIES = ["USD", "EUR", "GBP"]
CUTOFFS = ["2024-03-01", "2024-04-01", "2024-05-01", "2024-06-01", "2024-07-01"]
TZ_OFFSETS = [4, 5, 6, 7]
YEAR_START = dt.date(2024, 1, 1)
WEIGHT_V2 = dt.date(2024, 6, 15)    # new WMS: weight_kg, the old weight_grams column is empty
SERVICE_RENAME = dt.date(2024, 4, 8)  # legacy_service renamed to service_level


def make_data(rng: random.Random, shift: dict | None = None) -> dict[str, list[dict]]:
    customers, shipments, events, invoices = [], [], [], []
    n_c = rng.randint(40, 70)
    region_of = {}
    for cid in range(1, n_c + 1):
        region = rng.choice(REGIONS)
        region_of[cid] = region
        tier = rng.choices(TIERS, [1, 2, 4])[0]
        if rng.random() < 0.25:  # SCD2 history row
            customers.append(dict(customer_id=cid, customer_name=f"Shipper {cid:03d}", tier=rng.choice(TIERS),
                                  region=rng.choice(REGIONS), is_current="false"))
        customers.append(dict(customer_id=cid, customer_name=f"Shipper {cid:03d}", tier=tier,
                              region=None if rng.random() < 0.07 else region, is_current="true"))
    whs = [dict(warehouse_code=c, warehouse_city=n, country=k, capacity_pallets=rng.randint(800, 6000))
           for c, n, k in WAREHOUSES]
    boundary = [dt.date.fromisoformat(c) for c in CUTOFFS] + [YEAR_START]
    sid, eid, iid = 0, 0, 500000
    for cid in range(1, n_c + 1):
        for _ in range(rng.randint(3, 18)):
            day = rng.choice(boundary) if rng.random() < 0.08 else YEAR_START + dt.timedelta(days=rng.randint(-20, 340))
            if shift and region_of[cid] == shift["region"] and day >= dt.date.fromisoformat(shift["after"]) \
                    and rng.random() < shift["drop"]:
                continue  # real loss of volume: the shipment was never booked
            sid += 1
            hour = rng.choice(TZ_OFFSETS) - 1 if rng.random() < 0.3 else rng.randint(8, 20)
            created = dt.datetime.combine(day, dt.time()) + dt.timedelta(hours=hour, minutes=rng.randint(0, 59))
            service = rng.choices(SERVICES, [2, 5, 3])[0]
            grams = rng.randint(300, 250000)
            v2 = day >= WEIGHT_V2
            renamed = day >= SERVICE_RENAME
            carrier = rng.choice(CARRIERS)
            shipments.append(dict(
                shipment_id=sid, customer_id=cid, origin_warehouse=rng.choice(WAREHOUSES)[0],
                dest_country=rng.choice(DEST), created_at=created.isoformat(sep=" "),
                weight_grams=None if v2 else grams, weight_kg=f"{grams / 1000:.3f}" if v2 else None,
                service_level=service if renamed else None, legacy_service=None if renamed else service,
                carrier=carrier))
            # carrier scans; some shipments are still in transit at the extract
            transit = max(1, SLA_DAYS[service] + rng.choice([-1, -1, 0, 0, 0, 1, 2, 4]))
            scans = [("picked_up", created + dt.timedelta(hours=rng.randint(2, 20)))]
            scans.append(("in_transit", scans[0][1] + dt.timedelta(hours=rng.randint(6, 30))))
            if rng.random() < 0.06:
                scans.append(("exception", scans[1][1] + dt.timedelta(hours=rng.randint(3, 40))))
            delivered_at = created + dt.timedelta(days=transit, hours=rng.randint(0, 10))
            if delivered_at.date() <= dt.date(2024, 12, 31):
                scans.append(("delivered", delivered_at))
            for status, at in scans:
                eid += 1
                ev = dict(event_id=eid, shipment_id=sid, status=status, event_at=at.isoformat(sep=" "),
                          received_at=(at + dt.timedelta(minutes=rng.randint(1, 120))).isoformat(sep=" "))
                events.append(ev)
                if rng.random() < 0.08:  # the carrier API re-sent the event
                    events.append(dict(ev, received_at=(at + dt.timedelta(hours=5)).isoformat(sep=" ")))
            if rng.random() < 0.9:  # recent shipments may not be billed yet
                base = 4 + grams / 1000 * {"express": 3.1, "standard": 1.4, "economy": 0.8}[service]
                cur = rng.choices(CURRENCIES, [6, 3, 1])[0]
                for k in range(1 if rng.random() < 0.8 else 2):  # second line: an accessorial charge
                    iid += 1
                    amt = base if k == 0 else rng.uniform(5, 60)
                    invoices.append(dict(invoice_id=iid, shipment_id=sid, carrier=carrier,
                                         amount=f"{amt + rng.randint(1, 99) / 100:.2f}", currency=cur,
                                         billed_on=(day + dt.timedelta(days=rng.randint(1, 20))).isoformat()))
    rng.shuffle(events)
    fx = [dict(currency="USD", rate_to_usd="1.000000"), dict(currency="EUR", rate_to_usd=f"{1.05 + rng.random() * 0.1:.6f}"),
          dict(currency="GBP", rate_to_usd=f"{1.20 + rng.random() * 0.1:.6f}")]
    return dict(raw_customers=customers, raw_warehouses=whs, raw_shipments=shipments, raw_tracking_events=events,
                raw_freight_invoices=invoices, raw_fx_rates=fx)


SEEDS = [
    Seed("raw_customers", [("customer_id", "integer"), ("customer_name", "varchar"), ("tier", "varchar"),
                           ("region", "varchar"), ("is_current", "boolean")]),
    Seed("raw_warehouses", [("warehouse_code", "varchar"), ("warehouse_city", "varchar"), ("country", "varchar"),
                            ("capacity_pallets", "integer")]),
    Seed("raw_shipments", [("shipment_id", "integer"), ("customer_id", "integer"), ("origin_warehouse", "varchar"),
                           ("dest_country", "varchar"), ("created_at", "timestamp"), ("weight_grams", "integer"),
                           ("weight_kg", "decimal(12,3)"), ("service_level", "varchar"), ("legacy_service", "varchar"),
                           ("carrier", "varchar")]),
    Seed("raw_tracking_events", [("event_id", "integer"), ("shipment_id", "integer"), ("status", "varchar"),
                                 ("event_at", "timestamp"), ("received_at", "timestamp")]),
    Seed("raw_freight_invoices", [("invoice_id", "integer"), ("shipment_id", "integer"), ("carrier", "varchar"),
                                  ("amount", "decimal(12,2)"), ("currency", "varchar"), ("billed_on", "date")]),
    Seed("raw_fx_rates", [("currency", "varchar"), ("rate_to_usd", "decimal(10,6)")]),
]


def build_core(rng: random.Random) -> ProjectSpec:
    p = ProjectSpec(name="logistics", domain=DOMAIN)
    for s in SEEDS:
        p.seeds[s.name] = s
    cutoff, tz = rng.choice(CUTOFFS), rng.choice(TZ_OFFSETS)

    p.select("stg_customers", "staging", "raw_customers", [
        E("customer_id", kind="int", role="pk:customer"),
        E("customer_name", kind="str"),
        E("tier", kind="str", role="cat:tier"),
        E("region", "coalesce(region, 'UNASSIGNED')", "str", "cat:region", ["region"],
          [site("dropped_coalesce", "coalesce(region, 'UNASSIGNED')", "region", "customers without a region become NULL")]),
    ], where="is_current", where_sites=[site("fanout_double_count", "where is_current\n", "", "SCD history kept")])
    p.select("stg_warehouses", "staging", "raw_warehouses", [
        E("warehouse_code", kind="str", role="pk:warehouse"), E("warehouse_city", kind="str"),
        E("country", kind="str", role="cat:country"), E("capacity_pallets", kind="int", role="qty")])
    weight = "coalesce(weight_kg, weight_grams / 1000.0)"
    p.select("stg_shipments", "staging", "raw_shipments", [
        E("shipment_id", kind="int", role="pk:shipment"),
        E("customer_id", kind="int", role="fk:customer"),
        E("origin_warehouse", kind="str", role="fk:warehouse"),
        E("dest_country", kind="str", role="cat:dest_country"),
        E("shipped_date", f"cast(created_at - interval {tz} hour as date)", "date", "date", ["created_at"],
          [site("timezone_date_boundary", f"created_at - interval {tz} hour", "created_at",
                "ship date taken in UTC instead of the warehouse time zone")]),
        E("weight_kg", f"cast({weight} as decimal(12, 3))", "dec", "qty", ["weight_kg", "weight_grams"],
          [site("schema_change_mishandled", weight, "weight_kg", "pre-migration rows (grams only) lose their weight"),
           site("unit_currency_mixup", "weight_grams / 1000.0", "weight_grams / 100.0", "grams read as decagrams")]),
        E("service_level", "coalesce(service_level, legacy_service)", "str", "cat:service", ["service_level", "legacy_service"],
          [site("wrong_fallback_after_rename", "coalesce(service_level, legacy_service)", "coalesce(service_level, 'standard')",
                "pre-rename shipments all become standard")]),
        E("carrier", kind="str", role="cat:carrier"),
    ])
    p.dedup("stg_tracking_latest", "staging", "raw_tracking_events", ["event_id"], "received_at desc",
            sites=[site("dedup_wrong_key", "partition by event_id", "partition by shipment_id",
                        "dedup keeps one scan per shipment")],
            description="One row per carrier event (the carrier API re-sends events).")
    p.select("stg_tracking_events", "staging", "stg_tracking_latest", [
        E("event_id", kind="int", role="pk:event"), E("shipment_id", kind="int", role="fk:shipment"),
        E("status", kind="str", role="cat:status"), E("event_at", kind="ts", role="ts")])
    p.select("stg_freight_invoices", "staging", "raw_freight_invoices", [
        E("invoice_id", kind="int", role="pk:invoice"), E("shipment_id", kind="int", role="fk:shipment"),
        E("amount", "cast(amount as decimal(12, 2))", "dec", "money", ["amount"],
          [site("truncating_cast", "cast(amount as decimal(12, 2))", "cast(cast(amount as integer) as decimal(12, 2))",
                "freight rounded to whole units")]),
        E("currency", kind="str", role="cat:currency"), E("billed_on", kind="date", role="date")])
    p.select("stg_fx_rates", "staging", "raw_fx_rates", [
        E("currency", kind="str", role="pk:currency"), E("rate_to_usd", kind="dec", role="rate")])

    p.aggregate("int_shipment_tracking", "intermediate", "stg_tracking_events", ["shipment_id"], [
        E("first_scan_at", "min(event_at)", "ts", "ts", ["event_at"]),
        E("delivered_at", "min(case when status = 'delivered' then event_at end)", "ts", "ts", ["status", "event_at"]),
        E("n_exceptions", "sum(case when status = 'exception' then 1 else 0 end)", "int", "count", ["status"],
          [site("reversed_case_branch", "then 1 else 0 end", "then 0 else 1 end",
                "every non-exception scan counted as an exception")]),
        E("n_scans", "count(*)", "int", "count", []),
    ])
    sla = "case when s.service_level = 'express' then 2 when s.service_level = 'standard' then 5 else 9 end"
    transit = "date_diff('day', s.shipped_date, cast(t.delivered_at as date))"
    p.join("int_shipments_tracked", "intermediate", ("stg_shipments", "s"), ("int_shipment_tracking", "t"),
           [("shipment_id", "shipment_id")], [
               E("shipment_id", "s.shipment_id", "int", "pk:shipment", [("s", "shipment_id")]),
               E("customer_id", "s.customer_id", "int", "fk:customer", [("s", "customer_id")]),
               E("origin_warehouse", "s.origin_warehouse", "str", "fk:warehouse", [("s", "origin_warehouse")]),
               E("dest_country", "s.dest_country", "str", "cat:dest_country", [("s", "dest_country")]),
               E("shipped_date", "s.shipped_date", "date", "date", [("s", "shipped_date")]),
               E("service_level", "s.service_level", "str", "cat:service", [("s", "service_level")]),
               E("carrier", "s.carrier", "str", "cat:carrier", [("s", "carrier")]),
               E("weight_kg", "s.weight_kg", "dec", "qty", [("s", "weight_kg")]),
               E("transit_days", transit, "int", "qty", [("s", "shipped_date"), ("t", "delivered_at")]),
               E("is_late", f"{transit} > {sla}", "bool", "cat:flag",
                 [("s", "shipped_date"), ("t", "delivered_at"), ("s", "service_level")],
                 [site("off_by_one_filter", f"> {sla}", f">= {sla}", "on-SLA deliveries counted late")]),
               E("n_exceptions", "coalesce(t.n_exceptions, 0)", "int", "count", [("t", "n_exceptions")]),
               E("n_scans", "coalesce(t.n_scans, 0)", "int", "count", [("t", "n_scans")]),
           ], how="left", sites=[site("wrong_join_key", "on s.shipment_id = t.shipment_id", "on s.customer_id = t.shipment_id",
                                      "tracking joined on the customer id")])
    p.join("int_freight_usd", "intermediate", ("stg_freight_invoices", "f"), ("stg_fx_rates", "fx"),
           [("currency", "currency")], [
               E("invoice_id", "f.invoice_id", "int", "pk:invoice", [("f", "invoice_id")]),
               E("shipment_id", "f.shipment_id", "int", "fk:shipment", [("f", "shipment_id")]),
               E("billed_on", "f.billed_on", "date", "date", [("f", "billed_on")]),
               E("freight_usd", "cast(f.amount * fx.rate_to_usd as decimal(14, 2))", "dec", "money",
                 [("f", "amount"), ("fx", "rate_to_usd")],
                 [site("unit_currency_mixup", "f.amount * fx.rate_to_usd", "f.amount / fx.rate_to_usd",
                       "FX rate applied in the wrong direction")]),
           ])
    p.aggregate("int_shipment_freight", "intermediate", "int_freight_usd", ["shipment_id"], [
        E("freight_usd", "sum(freight_usd)", "dec", "money", ["freight_usd"]),
        E("n_invoice_lines", "count(*)", "int", "count", []),
    ], sites=[site("wrong_aggregation_grain", "group by shipment_id", "group by shipment_id, billed_on, invoice_id",
                   "one row per invoice line, so shipments fan out downstream")])
    p.join("int_shipments_costed", "intermediate", ("int_shipments_tracked", "s"), ("int_shipment_freight", "f"),
           [("shipment_id", "shipment_id")],
           [E(c.name, f"s.{c.name}", c.kind, c.role, [("s", c.name)]) for c in p.models["int_shipments_tracked"].cols] + [
               E("freight_usd", "coalesce(f.freight_usd, 0)", "dec", "money", [("f", "freight_usd")],
                 [site("dropped_coalesce", "coalesce(f.freight_usd, 0)", "f.freight_usd",
                       "unbilled shipments get NULL freight")])], how="left")
    p.select("int_shipments_recent", "intermediate", "int_shipments_costed",
             [E(c.name, kind=c.kind, role=c.role) for c in p.models["int_shipments_costed"].cols],
             where=f"shipped_date >= date '{cutoff}'",
             where_sites=[site("off_by_one_filter", f"shipped_date >= date '{cutoff}'", f"shipped_date > date '{cutoff}'",
                               "shipments on the cutoff day dropped")],
             description=f"Shipments in the reporting window (from {cutoff}).")
    p.join("int_customer_shipments", "intermediate", ("int_shipments_recent", "s"), ("stg_customers", "c"),
           [("customer_id", "customer_id")], [
               E("shipment_id", "s.shipment_id", "int", "pk:shipment", [("s", "shipment_id")]),
               E("customer_id", "s.customer_id", "int", "fk:customer", [("s", "customer_id")]),
               E("customer_name", "c.customer_name", "str", "", [("c", "customer_name")]),
               E("tier", "c.tier", "str", "cat:tier", [("c", "tier")]),
               E("region", "c.region", "str", "cat:region", [("c", "region")]),
               E("shipped_date", "s.shipped_date", "date", "date", [("s", "shipped_date")]),
               E("service_level", "s.service_level", "str", "cat:service", [("s", "service_level")]),
               E("weight_kg", "s.weight_kg", "dec", "qty", [("s", "weight_kg")]),
               E("freight_usd", "s.freight_usd", "dec", "money", [("s", "freight_usd")]),
           ], sites=[site("wrong_join_key", "on s.customer_id = c.customer_id", "on s.shipment_id = c.customer_id",
                          "shipments joined to customers on the shipment id")])
    p.aggregate("int_customer_first_shipment", "intermediate", "stg_shipments", ["customer_id"], [
        E("first_shipped_date", "min(shipped_date)", "date", "date", ["shipped_date"]),
        E("n_shipments_all_time", "count(*)", "int", "count", []),
    ], description="First shipment per customer, all history (no reporting cutoff).")
    p.select("int_customer_onboarding", "intermediate", "int_customer_first_shipment", [
        E("customer_id", kind="int", role="pk:customer"),
        E("onboarding_month", "cast(date_trunc('month', first_shipped_date) as date)", "date", "date", ["first_shipped_date"]),
        E("n_shipments_all_time", kind="int", role="count"),
    ])

    p.aggregate("on_time_by_service", "marts", "int_shipments_recent", ["service_level"], [
        E("n_shipments", "count(*)", "int", "count", []),
        E("n_late", "sum(case when is_late then 1 else 0 end)", "int", "count", ["is_late"]),
        E("n_with_exceptions", "sum(case when n_exceptions > 0 then 1 else 0 end)", "int", "count", ["n_exceptions"]),
        E("avg_scans", "round(avg(n_scans), 2)", "dec", "qty", ["n_scans"]),
        E("avg_freight_usd", "round(avg(freight_usd), 2)", "dec", "money", ["freight_usd"]),
    ])
    p.aggregate("lane_costs", "marts", "int_shipments_recent", ["origin_warehouse", "dest_country"], [
        E("n_shipments", "count(*)", "int", "count", []),
        E("weight_kg", "sum(weight_kg)", "dec", "qty", ["weight_kg"]),
        E("freight_usd", "sum(freight_usd)", "dec", "money", ["freight_usd"]),
    ])
    p.aggregate("customer_shipping_summary", "marts", "int_customer_shipments",
                ["customer_id", "customer_name", "tier", "region"], [
        E("n_shipments", "count(*)", "int", "count", []),
        E("weight_kg", "sum(weight_kg)", "dec", "qty", ["weight_kg"]),
        E("freight_usd", "sum(freight_usd)", "dec", "money", ["freight_usd"]),
    ])
    p.aggregate("region_summary", "marts", "customer_shipping_summary", ["region"], [
        E("n_customers", "count(*)", "int", "count", []),
        E("n_shipments", "sum(n_shipments)", "int", "count", ["n_shipments"]),
        E("freight_usd", "sum(freight_usd)", "dec", "money", ["freight_usd"]),
    ])
    p.aggregate("daily_shipments", "marts", "int_shipments_recent", ["shipped_date", "service_level"], [
        E("n_shipments", "count(*)", "int", "count", []),
        E("weight_kg", "sum(weight_kg)", "dec", "qty", ["weight_kg"]),
    ])
    p.aggregate("onboarding_cohorts", "marts", "int_customer_onboarding", ["onboarding_month"], [
        E("n_customers", "count(*)", "int", "count", []),
        E("n_shipments_all_time", "sum(n_shipments_all_time)", "int", "count", ["n_shipments_all_time"]),
    ])

    T = p.schema_tests
    T += [SchemaTest("on_time_by_service", "service_level", "unique"),
          SchemaTest("on_time_by_service", "service_level", "accepted_values", SERVICES),
          SchemaTest("customer_shipping_summary", "customer_id", "unique"),
          SchemaTest("region_summary", "region", "not_null"),
          SchemaTest("region_summary", "region", "accepted_values", REGIONS + ["UNASSIGNED"]),
          SchemaTest("daily_shipments", "shipped_date", "not_null"),
          SchemaTest("int_shipment_freight", "shipment_id", "unique"),
          SchemaTest("stg_tracking_events", "event_id", "unique"),
          SchemaTest("int_shipments_tracked", "shipment_id", "unique")]
    p.singular_tests.append(SingularTest(
        "assert_lane_freight_reconciles",
        f"-- freight on recent shipments must equal the sum over lanes\n"
        f"select 1\nfrom (select sum(freight_usd) as a from {ref('lane_costs')}) as l,\n"
        f"     (select sum(freight_usd) as b from {ref('int_freight_usd')} as f\n"
        f"      where f.shipment_id in (select shipment_id from {ref('int_shipments_recent')})) as s\n"
        f"where abs(coalesce(l.a, 0) - coalesce(s.b, 0)) > 0.01\n"))
    return p


def make_shift(rng: random.Random) -> dict:
    """Real change for false alarms: one region's shippers booked fewer shipments after a date."""
    return dict(region=rng.choice(REGIONS), after=rng.choice(["2024-08-01", "2024-09-01", "2024-10-01"]),
                drop=round(rng.uniform(0.2, 0.4), 2))


def filler_config(spec):
    from lineagerl.generator.filler import Anchor, Dim, FillerConfig
    anchors = [
        Anchor("int_shipments_costed", "shipments", "shipped_date",
               [Dim("customer_id", "stg_customers", "customer_id", ["tier", "region"]),
                Dim("origin_warehouse", "stg_warehouses", "warehouse_code", ["country"])]),
        Anchor("int_shipments_recent", "recent_shipments", "shipped_date",
               [Dim("customer_id", "stg_customers", "customer_id", ["tier"])]),
        Anchor("int_customer_shipments", "customer_shipments", "shipped_date"),
        Anchor("int_freight_usd", "freight", "billed_on"),
    ]
    return FillerConfig(anchors=[a for a in anchors if a.model in spec.models],
                        boundary_dates=CUTOFFS + [YEAR_START.isoformat()], money_thresholds=[10, 25, 50, 100, 250],
                        entity="customer_id",
                        recipe_weights={"trend": 2.5, "cohort": 2, "funnel": 1.5, "mix": 2, "unit_economics": 1.5,
                                        "chain": 1})
