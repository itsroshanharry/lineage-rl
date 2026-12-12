"""SaaS billing template: accounts (SCD), plans, subscriptions, invoices (re-sent feed, cents,
billing-system migration), FX rates.

Structure depends only on `structure_rng`; data only on `data_rng`. SQL constants (cutoffs,
timezone offset) come from fixed lists that the data always populates.
"""
from __future__ import annotations

import datetime as dt
import random

from lineagerl.generator.builders import E, ProjectSpec, SchemaTest, SingularTest, site
from lineagerl.generator.ir import Seed, ref

DOMAIN = "saas_billing"
COUNTRIES = ["US", "DE", "GB", "IN", "BR", "JP"]
INDUSTRIES = ["fintech", "health", "retail", "media", "logistics"]
PLANS = [("starter", "Starter", 2900, "monthly"), ("team", "Team", 9900, "monthly"),
         ("business", "Business", 29900, "monthly"), ("enterprise", "Enterprise", 899000, "annual")]
CURRENCIES = ["USD", "EUR", "GBP"]
CUTOFFS = ["2024-02-01", "2024-03-01", "2024-04-01", "2024-05-01", "2024-06-01"]
TZ_OFFSETS = [4, 5, 7, 8]
YEAR_START = dt.date(2024, 1, 1)
BILLING_V2 = dt.date(2024, 5, 20)  # new billing system: amounts in cents, `amount` column empty


def make_data(rng: random.Random, shift: dict | None = None) -> dict[str, list[dict]]:
    accounts, subs, invoices = [], [], []
    n_acc = rng.randint(50, 80)
    acc_country = {}
    for aid in range(1, n_acc + 1):
        created = YEAR_START - dt.timedelta(days=rng.randint(0, 500))
        country = rng.choice(COUNTRIES)
        acc_country[aid] = country
        ind = rng.choice(INDUSTRIES)
        if rng.random() < 0.25:  # SCD2 history row
            accounts.append(dict(account_id=aid, account_name=f"Acme {aid:03d}", country=rng.choice(COUNTRIES),
                                 industry=ind, is_current="false", created_on=created.isoformat()))
        accounts.append(dict(account_id=aid, account_name=f"Acme {aid:03d}", country=None if rng.random() < 0.07 else country,
                             industry=ind.upper() if rng.random() < 0.25 else ind, is_current="true",
                             created_on=created.isoformat()))
    plans = [dict(plan_code=c, plan_name=n, list_price_cents=p, billing_period=b) for c, n, p, b in PLANS]
    fx = [dict(currency="USD", rate_to_usd="1.000000"), dict(currency="EUR", rate_to_usd=f"{1.05 + rng.random() * 0.1:.6f}"),
          dict(currency="GBP", rate_to_usd=f"{1.20 + rng.random() * 0.1:.6f}")]
    boundary = [dt.date.fromisoformat(c) for c in CUTOFFS] + [YEAR_START]
    sid, iid = 0, 70000
    loaded = dt.datetime(2025, 1, 3, 2, 0)
    for aid in range(1, n_acc + 1):
        for _ in range(rng.randint(1, 3)):
            sid += 1
            start = YEAR_START + dt.timedelta(days=rng.randint(-60, 200))
            code = rng.choices([p[0] for p in PLANS], [5, 4, 2, 1])[0]
            legacy = start < dt.date(2024, 2, 1) and rng.random() < 0.7
            trial = rng.random() < 0.15
            subs.append(dict(subscription_id=sid, account_id=aid, plan_code=None if legacy else code,
                             legacy_plan=code if legacy else None,
                             requested_plan=rng.choice([p[0] for p in PLANS]),
                             started_on=start.isoformat(), seats=rng.randint(1, 40), is_trial="true" if trial else "false",
                             currency=rng.choices(CURRENCIES, [6, 3, 2])[0]))
            day = start
            while day <= dt.date(2024, 12, 31):
                if rng.random() < 0.1:
                    day = rng.choice(boundary) if rng.random() < 0.5 else day
                if shift and acc_country[aid] == shift["country"] and day >= dt.date.fromisoformat(shift["after"]) \
                        and rng.random() < shift["drop"]:
                    day += dt.timedelta(days=30)
                    continue  # real churn: the invoice was never issued
                iid += 1
                hour = rng.choice(TZ_OFFSETS) - 1 if rng.random() < 0.3 else rng.randint(9, 20)
                issued = dt.datetime.combine(day, dt.time()) + dt.timedelta(hours=hour, minutes=rng.randint(0, 59))
                cents = rng.randint(1500, 120000)
                v2 = day >= BILLING_V2
                inv = dict(invoice_id=iid, subscription_id=sid, issued_at=issued.isoformat(sep=" "),
                           amount=None if v2 else f"{cents / 100:.2f}", amount_cents=cents if v2 else None,
                           discount_amount=rng.choice([None, None, "5.00", "10.00", "25.00"]),
                           status=rng.choices(["paid", "open", "void"], [8, 1, 1])[0],
                           updated_at=(loaded + dt.timedelta(minutes=rng.randint(0, 900))).isoformat(sep=" "))
                invoices.append(inv)
                if rng.random() < 0.08:  # re-sent row with a corrected status
                    invoices.append(dict(inv, status="paid", updated_at=(loaded + dt.timedelta(days=1)).isoformat(sep=" ")))
                day += dt.timedelta(days=rng.choice([28, 30, 31]))
    rng.shuffle(invoices)
    # Prices vary with the data seed (drawn last, so the other tables are unchanged): a seed table that is the
    # same on every seed would let a hard-coded root-cause table pass the held-out check.
    for p in plans:
        p["list_price_cents"] = int(round(p["list_price_cents"] * rng.uniform(0.8, 1.25), -2))
    return dict(raw_accounts=accounts, raw_plans=plans, raw_subscriptions=subs, raw_invoices=invoices, raw_fx_rates=fx)


SEEDS = [
    Seed("raw_accounts", [("account_id", "integer"), ("account_name", "varchar"), ("country", "varchar"),
                          ("industry", "varchar"), ("is_current", "boolean"), ("created_on", "date")]),
    Seed("raw_plans", [("plan_code", "varchar"), ("plan_name", "varchar"), ("list_price_cents", "integer"),
                       ("billing_period", "varchar")]),
    Seed("raw_subscriptions", [("subscription_id", "integer"), ("account_id", "integer"), ("plan_code", "varchar"),
                               ("legacy_plan", "varchar"), ("requested_plan", "varchar"), ("started_on", "date"),
                               ("seats", "integer"), ("is_trial", "boolean"), ("currency", "varchar")]),
    Seed("raw_invoices", [("invoice_id", "integer"), ("subscription_id", "integer"), ("issued_at", "timestamp"),
                          ("amount", "decimal(12,2)"), ("amount_cents", "integer"), ("discount_amount", "decimal(10,2)"),
                          ("status", "varchar"), ("updated_at", "timestamp")]),
    Seed("raw_fx_rates", [("currency", "varchar"), ("rate_to_usd", "decimal(10,6)")]),
]


def build_core(rng: random.Random) -> ProjectSpec:
    p = ProjectSpec(name="billing", domain=DOMAIN)
    for s in SEEDS:
        p.seeds[s.name] = s
    cutoff, tz = rng.choice(CUTOFFS), rng.choice(TZ_OFFSETS)

    # ---------------- staging
    p.select("stg_accounts", "staging", "raw_accounts", [
        E("account_id", kind="int", role="pk:account"),
        E("account_name", kind="str"),
        E("country", "coalesce(country, 'ZZ')", "str", "cat:country", ["country"],
          [site("dropped_coalesce", "coalesce(country, 'ZZ')", "country", "unknown country becomes NULL")]),
        E("industry", "lower(industry)", "str", "cat:industry", ["industry"]),
    ], where="is_current", where_sites=[site("fanout_double_count", "where is_current\n", "", "SCD history kept")],
        description="Current account records.")
    p.select("stg_plans", "staging", "raw_plans", [
        E("plan_code", kind="str", role="pk:plan"),
        E("plan_name", kind="str"),
        E("list_price", "cast(list_price_cents / 100.0 as decimal(12, 2))", "dec", "money", ["list_price_cents"],
          [site("unit_currency_mixup", "list_price_cents / 100.0", "list_price_cents / 10.0",
                "cents converted with the wrong factor")]),
        E("billing_period", kind="str", role="cat:period"),
    ])
    p.select("stg_subscriptions", "staging", "raw_subscriptions", [
        E("subscription_id", kind="int", role="pk:subscription"),
        E("account_id", kind="int", role="fk:account"),
        E("plan_code", "coalesce(plan_code, legacy_plan)", "str", "cat:plan", ["plan_code", "legacy_plan"],
          [site("wrong_fallback_after_rename", "coalesce(plan_code, legacy_plan)", "coalesce(plan_code, requested_plan)",
                "migrated subscriptions fall back to the requested plan")]),
        E("started_on", kind="date", role="date"),
        E("seats", kind="int", role="qty"),
        E("is_trial", kind="bool", role="flag"),
        E("currency", kind="str", role="cat:currency"),
    ])
    p.dedup("stg_invoices_latest", "staging", "raw_invoices", ["invoice_id"], "updated_at desc",
            sites=[site("dedup_wrong_key", "partition by invoice_id", "partition by subscription_id",
                        "dedup keeps one invoice per subscription")],
            description="Latest version of each invoice (the feed re-sends corrected rows).")
    amount_sql = "coalesce(amount, cast(amount_cents / 100.0 as decimal(12, 2)))"
    p.select("stg_invoices", "staging", "stg_invoices_latest", [
        E("invoice_id", kind="int", role="pk:invoice"),
        E("subscription_id", kind="int", role="fk:subscription"),
        E("invoice_date", f"cast(issued_at - interval {tz} hour as date)", "date", "date", ["issued_at"],
          [site("timezone_date_boundary", f"issued_at - interval {tz} hour", "issued_at",
                "invoice date taken in UTC instead of local time")]),
        E("gross_amount", amount_sql, "dec", "money", ["amount", "amount_cents"],
          [site("schema_change_mishandled", amount_sql, "amount", "billing-v2 rows (cents only) become NULL")]),
        E("discount_amount", "coalesce(discount_amount, 0)", "dec", "money", ["discount_amount"],
          [site("dropped_coalesce", "coalesce(discount_amount, 0)", "discount_amount", "missing discount nulls the net")]),
        E("status", kind="str", role="cat:status"),
    ])
    p.select("stg_fx_rates", "staging", "raw_fx_rates", [
        E("currency", kind="str", role="pk:currency"), E("rate_to_usd", kind="dec", role="rate")])

    # ---------------- intermediate
    p.join("int_subscriptions_enriched", "intermediate", ("stg_subscriptions", "s"), ("stg_plans", "pl"),
           [("plan_code", "plan_code")], [
               E("subscription_id", "s.subscription_id", "int", "pk:subscription", [("s", "subscription_id")]),
               E("account_id", "s.account_id", "int", "fk:account", [("s", "account_id")]),
               E("plan_code", "s.plan_code", "str", "cat:plan", [("s", "plan_code")]),
               E("billing_period", "pl.billing_period", "str", "cat:period", [("pl", "billing_period")]),
               E("currency", "s.currency", "str", "cat:currency", [("s", "currency")]),
               E("started_on", "s.started_on", "date", "date", [("s", "started_on")]),
               E("mrr", "case when s.is_trial then 0 else cast(pl.list_price * s.seats as decimal(14, 2)) end", "dec",
                 "money", [("s", "is_trial"), ("pl", "list_price"), ("s", "seats")],
                 [site("reversed_case_branch", "then 0 else cast(pl.list_price * s.seats as decimal(14, 2)) end",
                       "then cast(pl.list_price * s.seats as decimal(14, 2)) else 0 end", "trials billed, payers zeroed")]),
           ])
    p.join("int_invoices_net", "intermediate", ("stg_invoices", "i"), ("int_subscriptions_enriched", "s"),
           [("subscription_id", "subscription_id")], [
               E("invoice_id", "i.invoice_id", "int", "pk:invoice", [("i", "invoice_id")]),
               E("subscription_id", "i.subscription_id", "int", "fk:subscription", [("i", "subscription_id")]),
               E("account_id", "s.account_id", "int", "fk:account", [("s", "account_id")]),
               E("plan_code", "s.plan_code", "str", "cat:plan", [("s", "plan_code")]),
               E("invoice_date", "i.invoice_date", "date", "date", [("i", "invoice_date")]),
               E("status", "i.status", "str", "cat:status", [("i", "status")]),
               E("currency", "s.currency", "str", "cat:currency", [("s", "currency")]),
               E("net_amount", "cast(i.gross_amount - i.discount_amount as decimal(12, 2))", "dec", "money",
                 [("i", "gross_amount"), ("i", "discount_amount")],
                 [site("truncating_cast", "cast(i.gross_amount - i.discount_amount as decimal(12, 2))",
                       "cast(cast(i.gross_amount - i.discount_amount as integer) as decimal(12, 2))",
                       "net amount rounded to whole units")]),
           ], sites=[site("wrong_join_key", "on i.subscription_id = s.subscription_id", "on i.subscription_id = s.account_id",
                          "invoices joined to subscriptions on the account id")])
    p.join("int_invoices_usd", "intermediate", ("int_invoices_net", "i"), ("stg_fx_rates", "fx"),
           [("currency", "currency")], [
               E("invoice_id", "i.invoice_id", "int", "pk:invoice", [("i", "invoice_id")]),
               E("subscription_id", "i.subscription_id", "int", "fk:subscription", [("i", "subscription_id")]),
               E("account_id", "i.account_id", "int", "fk:account", [("i", "account_id")]),
               E("plan_code", "i.plan_code", "str", "cat:plan", [("i", "plan_code")]),
               E("invoice_date", "i.invoice_date", "date", "date", [("i", "invoice_date")]),
               E("status", "i.status", "str", "cat:status", [("i", "status")]),
               E("amount_usd", "cast(i.net_amount * fx.rate_to_usd as decimal(14, 2))", "dec", "money",
                 [("i", "net_amount"), ("fx", "rate_to_usd")],
                 [site("unit_currency_mixup", "i.net_amount * fx.rate_to_usd", "i.net_amount / fx.rate_to_usd",
                       "FX rate applied in the wrong direction")]),
           ])
    p.select("int_invoices_paid", "intermediate", "int_invoices_usd",
             [E(c.name, kind=c.kind, role=c.role) for c in p.models["int_invoices_usd"].cols],
             where=f"status = 'paid'\n  and invoice_date >= date '{cutoff}'",
             where_sites=[site("off_by_one_filter", f"invoice_date >= date '{cutoff}'", f"invoice_date > date '{cutoff}'",
                               "invoices on the cutoff day dropped")],
             description=f"Paid invoices in the reporting window (from {cutoff}).")
    p.aggregate("int_subscription_billings", "intermediate", "int_invoices_paid", ["subscription_id"], [
        E("billed_usd", "sum(amount_usd)", "dec", "money", ["amount_usd"]),
        E("n_invoices", "count(*)", "int", "count", []),
    ], sites=[site("wrong_aggregation_grain", "group by subscription_id", "group by subscription_id, invoice_date",
                   "one row per invoice date, so subscriptions fan out downstream")])
    p.join("int_account_billings", "intermediate", ("int_subscription_billings", "b"), ("int_subscriptions_enriched", "s"),
           [("subscription_id", "subscription_id")], [
               E("subscription_id", "b.subscription_id", "int", "fk:subscription", [("b", "subscription_id")]),
               E("account_id", "s.account_id", "int", "fk:account", [("s", "account_id")]),
               E("plan_code", "s.plan_code", "str", "cat:plan", [("s", "plan_code")]),
               E("billed_usd", "b.billed_usd", "dec", "money", [("b", "billed_usd")]),
               E("n_invoices", "b.n_invoices", "int", "count", [("b", "n_invoices")]),
           ])
    p.join("int_account_revenue", "intermediate", ("int_account_billings", "b"), ("stg_accounts", "a"),
           [("account_id", "account_id")], [
               E("subscription_id", "b.subscription_id", "int", "fk:subscription", [("b", "subscription_id")]),
               E("account_id", "b.account_id", "int", "fk:account", [("b", "account_id")]),
               E("account_name", "a.account_name", "str", "", [("a", "account_name")]),
               E("country", "a.country", "str", "cat:country", [("a", "country")]),
               E("industry", "a.industry", "str", "cat:industry", [("a", "industry")]),
               E("plan_code", "b.plan_code", "str", "cat:plan", [("b", "plan_code")]),
               E("billed_usd", "b.billed_usd", "dec", "money", [("b", "billed_usd")]),
           ], sites=[site("wrong_join_key", "on b.account_id = a.account_id", "on b.subscription_id = a.account_id",
                          "billings joined to accounts on the subscription id")])
    p.aggregate("int_account_first_invoice", "intermediate", "int_invoices_usd", ["account_id"], [
        E("first_invoice_date", "min(invoice_date)", "date", "date", ["invoice_date"]),
        E("n_invoices_all_time", "count(*)", "int", "count", []),
    ], where="status != 'void'", description="First invoice per account, all history (no reporting cutoff).")
    p.select("int_account_cohorts", "intermediate", "int_account_first_invoice", [
        E("account_id", kind="int", role="pk:account"),
        E("cohort_month", "cast(date_trunc('month', first_invoice_date) as date)", "date", "date", ["first_invoice_date"]),
        E("n_invoices_all_time", kind="int", role="count"),
    ])

    # ---------------- marts
    p.aggregate("revenue_by_country", "marts", "int_account_revenue", ["country"], [
        E("n_accounts", "count(distinct account_id)", "int", "count", ["account_id"]),
        E("billed_usd", "sum(billed_usd)", "dec", "money", ["billed_usd"]),
    ])
    p.aggregate("revenue_by_plan", "marts", "int_account_billings", ["plan_code"], [
        E("n_subscriptions", "count(*)", "int", "count", []),
        E("billed_usd", "sum(billed_usd)", "dec", "money", ["billed_usd"]),
        E("n_invoices", "sum(n_invoices)", "int", "count", ["n_invoices"]),
    ])
    p.aggregate("account_ltv", "marts", "int_account_revenue", ["account_id", "account_name", "country", "industry"], [
        E("lifetime_billed_usd", "sum(billed_usd)", "dec", "money", ["billed_usd"]),
        E("n_subscriptions", "count(*)", "int", "count", []),
    ])
    p.aggregate("industry_summary", "marts", "account_ltv", ["industry"], [
        E("n_accounts", "count(*)", "int", "count", []),
        E("industry_billed_usd", "sum(lifetime_billed_usd)", "dec", "money", ["lifetime_billed_usd"]),
    ])
    p.aggregate("monthly_billings", "marts", "int_invoices_paid", ["invoice_date"], [
        E("n_invoices", "count(*)", "int", "count", []),
        E("billed_usd", "sum(amount_usd)", "dec", "money", ["amount_usd"]),
    ])
    p.aggregate("contracted_mrr", "marts", "int_subscriptions_enriched", ["plan_code", "billing_period"], [
        E("n_subscriptions", "count(*)", "int", "count", []),
        E("mrr", "sum(mrr)", "dec", "money", ["mrr"]),
    ])
    p.aggregate("activation_cohorts", "marts", "int_account_cohorts", ["cohort_month"], [
        E("n_accounts", "count(*)", "int", "count", []),
        E("n_invoices_all_time", "sum(n_invoices_all_time)", "int", "count", ["n_invoices_all_time"]),
    ])

    T = p.schema_tests
    T += [SchemaTest("revenue_by_country", "country", "not_null"), SchemaTest("revenue_by_country", "country", "unique"),
          SchemaTest("revenue_by_country", "country", "accepted_values", COUNTRIES + ["ZZ"]),
          SchemaTest("revenue_by_plan", "plan_code", "accepted_values", [p_[0] for p_ in PLANS]),
          SchemaTest("revenue_by_plan", "billed_usd", "not_null"),
          SchemaTest("account_ltv", "account_id", "unique"), SchemaTest("account_ltv", "account_id", "not_null"),
          SchemaTest("industry_summary", "industry", "accepted_values", INDUSTRIES),
          SchemaTest("monthly_billings", "invoice_date", "not_null"),
          SchemaTest("contracted_mrr", "plan_code", "not_null"),
          SchemaTest("int_subscription_billings", "subscription_id", "unique"),
          SchemaTest("stg_invoices", "invoice_id", "unique"),
          SchemaTest("int_invoices_net", "net_amount", "not_null")]
    p.singular_tests.append(SingularTest(
        "assert_country_revenue_matches_billings",
        f"-- every paid invoice's USD amount must land in exactly one country\n"
        f"select 1\nfrom (select sum(billed_usd) as a from {ref('revenue_by_country')}) as r,\n"
        f"     (select sum(amount_usd) as b from {ref('int_invoices_paid')}) as i\n"
        f"where abs(coalesce(r.a, 0) - coalesce(i.b, 0)) > 0.01\n"))
    return p


def make_shift(rng: random.Random) -> dict:
    """Real churn for false-alarm tasks: a share of one country's invoices after a date never issued."""
    return dict(country=rng.choice(COUNTRIES), after=rng.choice(["2024-07-01", "2024-08-01", "2024-09-01"]),
                drop=round(rng.uniform(0.2, 0.4), 2))


def filler_config(spec):
    from lineagerl.generator.filler import Anchor, Dim, FillerConfig
    anchors = [
        Anchor("int_invoices_usd", "invoices", "invoice_date",
               [Dim("account_id", "stg_accounts", "account_id", ["country", "industry"])]),
        Anchor("int_invoices_paid", "paid_invoices", "invoice_date"),
        Anchor("int_account_revenue", "account_revenue", None),
        Anchor("int_subscriptions_enriched", "subscriptions", "started_on",
               [Dim("account_id", "stg_accounts", "account_id", ["country"])]),
    ]
    return FillerConfig(anchors=[a for a in anchors if a.model in spec.models],
                        boundary_dates=CUTOFFS + [YEAR_START.isoformat()], money_thresholds=[50, 100, 500, 1000, 5000], entity="account_id",
                        recipe_weights={"trend": 2.5, "cohort": 3, "funnel": 2.5, "mix": 1.5, "unit_economics": 0.5, "chain": 1})
