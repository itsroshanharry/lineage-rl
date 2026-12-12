"""Ad-spend analytics template: campaigns (SCD), Google spend (micros), Meta spend (API v2
migration: renamed date column, new amount column, weekly legacy rows), conversion pixel feed
(re-sent events, UTC timestamps), FX rates.

Structure depends only on `structure_rng`; data only on `data_rng`.
"""
from __future__ import annotations

import datetime as dt
import random

from lineagerl.generator.builders import E, ProjectSpec, SchemaTest, SingularTest, site
from lineagerl.generator.ir import Seed, ref

DOMAIN = "ad_spend"
CHANNELS = ["search", "social", "display", "video"]
REGIONS = ["NA", "EMEA", "APAC", "LATAM"]
OBJECTIVES = ["awareness", "traffic", "conversions"]
CURRENCIES = ["USD", "EUR", "GBP"]
CUTOFFS = ["2024-03-04", "2024-04-01", "2024-05-06", "2024-06-03", "2024-07-01"]  # Mondays
TZ_OFFSETS = [5, 6, 7, 8]
YEAR_START = dt.date(2024, 1, 1)
META_V2 = dt.date(2024, 6, 10)


def make_data(rng: random.Random, shift: dict | None = None) -> dict[str, list[dict]]:
    campaigns, google, meta, conv = [], [], [], []
    n_c = rng.randint(40, 65)
    info = {}
    for cid in range(1, n_c + 1):
        platform = rng.choice(["google", "meta"])
        channel = rng.choice(CHANNELS[:2] if platform == "google" else CHANNELS[1:])
        region = rng.choice(REGIONS)
        start = YEAR_START + dt.timedelta(days=rng.randint(-30, 150))
        end = start + dt.timedelta(days=rng.randint(40, 250))
        objective = rng.choice(OBJECTIVES)  # awareness campaigns run no conversion pixel
        info[cid] = (platform, region, start, end, rng.choice(CURRENCIES[:2] if platform == "meta" else CURRENCIES),
                     objective)
        name = f"{channel[:3].upper()}-{region}-{cid:03d}"
        if rng.random() < 0.25:
            campaigns.append(dict(campaign_id=cid, campaign_name=name + "-old", channel=channel, region=rng.choice(REGIONS),
                                  objective=rng.choice(OBJECTIVES), is_current="false", platform=platform))
        campaigns.append(dict(campaign_id=cid, campaign_name=name, channel=channel,
                              region=None if rng.random() < 0.07 else region, objective=objective,
                              is_current="true", platform=platform))
    boundary = {dt.date.fromisoformat(c) for c in CUTOFFS} | {YEAR_START}
    for cid, (platform, region, start, end, cur, objective) in info.items():
        day = max(start, YEAR_START - dt.timedelta(days=14))
        while day <= min(end, dt.date(2024, 12, 31)):
            legacy_week = platform == "meta" and day < META_V2
            step = 7 if legacy_week else 1
            if legacy_week:
                day -= dt.timedelta(days=day.weekday())  # weekly legacy rows start on Monday
            dropped = shift and region == shift["region"] and day >= dt.date.fromisoformat(shift["after"]) \
                and rng.random() < shift["drop"]
            spend = rng.randint(2000, 90000) / 100 * step
            clicks, imps = rng.randint(5, 400) * step, rng.randint(1000, 40000) * step
            if not dropped and (rng.random() < 0.85 or day in boundary):
                if platform == "google":
                    google.append(dict(segment_date=day.isoformat(), campaign_id=cid, cost_micros=int(spend * 1_000_000),
                                       clicks=clicks, impressions=imps, currency=cur))
                else:
                    meta.append(dict(campaign_id=cid, date_start=None if not legacy_week else day.isoformat(),
                                     date_stop=(day + dt.timedelta(days=step - 1)).isoformat(),
                                     report_date=None if legacy_week else day.isoformat(),
                                     spend=f"{spend:.2f}" if legacy_week else None,
                                     amount_spent=None if legacy_week else f"{spend:.2f}",
                                     clicks=clicks, impressions=imps, account_currency=cur))
                n_conv = 0 if objective == "awareness" else rng.choices([0, 1, 2, 3], [4, 3, 2, 1])[0] * (2 if step == 7 else 1)
                for _ in range(n_conv):
                    hour = rng.choice(TZ_OFFSETS) - 1 if rng.random() < 0.3 else rng.randint(9, 22)
                    ts = dt.datetime.combine(day, dt.time()) + dt.timedelta(hours=hour, minutes=rng.randint(0, 59))
                    ev = dict(conversion_id=len(conv) + 1, campaign_id=cid, converted_at=ts.isoformat(sep=" "),
                              revenue=f"{rng.randint(500, 40000) / 100 + rng.randint(1, 49) / 10000:.4f}",
                              is_test="true" if rng.random() < 0.06 else "false",
                              received_at=(ts + dt.timedelta(minutes=rng.randint(1, 90))).isoformat(sep=" "))
                    conv.append(ev)
                    if rng.random() < 0.08:  # pixel re-sent the event later
                        conv.append(dict(ev, received_at=(ts + dt.timedelta(hours=6)).isoformat(sep=" ")))
            day += dt.timedelta(days=step)
    rng.shuffle(conv)
    fx = [dict(currency="USD", rate_to_usd="1.000000"), dict(currency="EUR", rate_to_usd=f"{1.05 + rng.random() * 0.1:.6f}"),
          dict(currency="GBP", rate_to_usd=f"{1.20 + rng.random() * 0.1:.6f}")]
    return dict(raw_campaigns=campaigns, raw_google_spend=google, raw_meta_spend=meta, raw_conversions=conv,
                raw_fx_rates=fx)


SEEDS = [
    Seed("raw_campaigns", [("campaign_id", "integer"), ("campaign_name", "varchar"), ("channel", "varchar"),
                           ("region", "varchar"), ("objective", "varchar"), ("is_current", "boolean"),
                           ("platform", "varchar")]),
    Seed("raw_google_spend", [("segment_date", "date"), ("campaign_id", "integer"), ("cost_micros", "bigint"),
                              ("clicks", "integer"), ("impressions", "integer"), ("currency", "varchar")]),
    Seed("raw_meta_spend", [("campaign_id", "integer"), ("date_start", "date"), ("date_stop", "date"),
                            ("report_date", "date"), ("spend", "decimal(12,2)"), ("amount_spent", "decimal(12,2)"),
                            ("clicks", "integer"), ("impressions", "integer"), ("account_currency", "varchar")]),
    Seed("raw_conversions", [("conversion_id", "integer"), ("campaign_id", "integer"), ("converted_at", "timestamp"),
                             ("revenue", "decimal(12,4)"), ("is_test", "boolean"), ("received_at", "timestamp")]),
    Seed("raw_fx_rates", [("currency", "varchar"), ("rate_to_usd", "decimal(10,6)")]),
]


def build_core(rng: random.Random) -> ProjectSpec:
    p = ProjectSpec(name="ads", domain=DOMAIN)
    for s in SEEDS:
        p.seeds[s.name] = s
    cutoff, tz = rng.choice(CUTOFFS), rng.choice(TZ_OFFSETS)
    spend_cols = ["spend_date", "campaign_id", "platform", "spend_local", "clicks", "impressions", "currency"]

    p.select("stg_campaigns", "staging", "raw_campaigns", [
        E("campaign_id", kind="int", role="pk:campaign"),
        E("campaign_name", kind="str"),
        E("channel", kind="str", role="cat:channel"),
        E("region", "coalesce(region, 'GLOBAL')", "str", "cat:region", ["region"],
          [site("dropped_coalesce", "coalesce(region, 'GLOBAL')", "region", "campaigns without a region become NULL")]),
        E("objective", kind="str", role="cat:objective"),
    ], where="is_current", where_sites=[site("fanout_double_count", "where is_current\n", "", "SCD history kept")])
    p.select("stg_google_spend", "staging", "raw_google_spend", [
        E("spend_date", "segment_date", "date", "date", ["segment_date"]),
        E("campaign_id", kind="int", role="fk:campaign"),
        E("platform", "'google'", "str", "cat:platform"),
        E("spend_local", "cast(cost_micros / 1000000.0 as decimal(12, 2))", "dec", "money", ["cost_micros"],
          [site("unit_currency_mixup", "cost_micros / 1000000.0", "cost_micros / 1000.0", "micros treated as millis")]),
        E("clicks", kind="int", role="qty"), E("impressions", kind="int", role="qty"),
        E("currency", kind="str", role="cat:currency"),
    ])
    spend_sql = "coalesce(amount_spent, spend)"
    p.select("stg_meta_spend", "staging", "raw_meta_spend", [
        E("spend_date", "coalesce(report_date, date_start)", "date", "date", ["report_date", "date_start"],
          [site("wrong_fallback_after_rename", "coalesce(report_date, date_start)", "coalesce(report_date, date_stop)",
                "legacy weekly rows dated by their last day")]),
        E("campaign_id", kind="int", role="fk:campaign"),
        E("platform", "'meta'", "str", "cat:platform"),
        E("spend_local", spend_sql, "dec", "money", ["amount_spent", "spend"],
          [site("schema_change_mishandled", spend_sql, "spend", "API v2 rows (amount_spent only) become NULL")]),
        E("clicks", kind="int", role="qty"), E("impressions", kind="int", role="qty"),
        E("currency", "account_currency", "str", "cat:currency", ["account_currency"]),
    ])
    p.dedup("stg_conversions_latest", "staging", "raw_conversions", ["conversion_id"], "received_at desc",
            sites=[site("dedup_wrong_key", "partition by conversion_id", "partition by campaign_id",
                        "dedup keeps one conversion per campaign")],
            description="One row per conversion (the pixel re-sends events).")
    p.select("stg_conversions", "staging", "stg_conversions_latest", [
        E("conversion_id", kind="int", role="pk:conversion"),
        E("campaign_id", kind="int", role="fk:campaign"),
        E("conversion_date", f"cast(converted_at - interval {tz} hour as date)", "date", "date", ["converted_at"],
          [site("timezone_date_boundary", f"converted_at - interval {tz} hour", "converted_at",
                "conversion date taken in UTC instead of the account time zone")]),
        E("revenue", "cast(revenue as decimal(12, 2))", "dec", "money", ["revenue"],
          [site("truncating_cast", "cast(revenue as decimal(12, 2))", "cast(cast(revenue as integer) as decimal(12, 2))",
                "revenue rounded to whole units")]),
        E("is_test", kind="bool", role="flag"),
    ])
    p.select("stg_fx_rates", "staging", "raw_fx_rates", [
        E("currency", kind="str", role="pk:currency"), E("rate_to_usd", kind="dec", role="rate")])

    p.union("int_spend", "intermediate", ["stg_google_spend", "stg_meta_spend"], spend_cols,
            description="Daily (or weekly, legacy Meta) spend rows from both platforms.")
    p.join("int_spend_usd", "intermediate", ("int_spend", "s"), ("stg_fx_rates", "fx"), [("currency", "currency")], [
        E("spend_date", "s.spend_date", "date", "date", [("s", "spend_date")]),
        E("campaign_id", "s.campaign_id", "int", "fk:campaign", [("s", "campaign_id")]),
        E("platform", "s.platform", "str", "cat:platform", [("s", "platform")]),
        E("spend_usd", "cast(s.spend_local * fx.rate_to_usd as decimal(14, 2))", "dec", "money",
          [("s", "spend_local"), ("fx", "rate_to_usd")],
          [site("unit_currency_mixup", "s.spend_local * fx.rate_to_usd", "s.spend_local / fx.rate_to_usd",
                "FX rate applied in the wrong direction")]),
        E("clicks", "s.clicks", "int", "qty", [("s", "clicks")]),
        E("impressions", "s.impressions", "int", "qty", [("s", "impressions")]),
    ])
    p.select("int_spend_recent", "intermediate", "int_spend_usd",
             [E(c.name, kind=c.kind, role=c.role) for c in p.models["int_spend_usd"].cols],
             where=f"spend_date >= date '{cutoff}'",
             where_sites=[site("off_by_one_filter", f"spend_date >= date '{cutoff}'", f"spend_date > date '{cutoff}'",
                               "spend on the cutoff day dropped")],
             description=f"Spend in the reporting window (from {cutoff}).")
    p.aggregate("int_campaign_spend", "intermediate", "int_spend_recent", ["campaign_id"], [
        E("spend_usd", "sum(spend_usd)", "dec", "money", ["spend_usd"]),
        E("clicks", "sum(clicks)", "int", "qty", ["clicks"]),
        E("impressions", "sum(impressions)", "int", "qty", ["impressions"]),
    ], sites=[site("wrong_aggregation_grain", "group by campaign_id", "group by campaign_id, platform, spend_date",
                   "one row per day, so campaigns fan out downstream")])
    p.select("int_conversions_valued", "intermediate", "stg_conversions", [
        E("conversion_id", kind="int", role="pk:conversion"),
        E("campaign_id", kind="int", role="fk:campaign"),
        E("conversion_date", kind="date", role="date"),
        E("revenue_attributed", "case when is_test then 0 else revenue end", "dec", "money", ["is_test", "revenue"],
          [site("reversed_case_branch", "then 0 else revenue end", "then revenue else 0 end",
                "test conversions counted, real ones zeroed")]),
    ], where=f"conversion_date >= date '{cutoff}'")
    p.aggregate("int_campaign_conversions", "intermediate", "int_conversions_valued", ["campaign_id"], [
        E("n_conversions", "count(*)", "int", "count", []),
        E("revenue", "sum(revenue_attributed)", "dec", "money", ["revenue_attributed"]),
    ])
    p.join("int_campaign_results", "intermediate", ("int_campaign_spend", "s"), ("int_campaign_conversions", "c"),
           [("campaign_id", "campaign_id")], [
               E("campaign_id", "s.campaign_id", "int", "pk:campaign", [("s", "campaign_id")]),
               E("spend_usd", "s.spend_usd", "dec", "money", [("s", "spend_usd")]),
               E("clicks", "s.clicks", "int", "qty", [("s", "clicks")]),
               E("n_conversions", "coalesce(c.n_conversions, 0)", "int", "count", [("c", "n_conversions")]),
               E("revenue", "coalesce(c.revenue, 0)", "dec", "money", [("c", "revenue")],
                 [site("dropped_coalesce", "coalesce(c.revenue, 0)", "c.revenue",
                       "campaigns without conversions get NULL revenue")]),
           ], how="left")
    p.join("int_campaign_performance", "intermediate", ("int_campaign_results", "r"), ("stg_campaigns", "cm"),
           [("campaign_id", "campaign_id")], [
               E("campaign_id", "r.campaign_id", "int", "pk:campaign", [("r", "campaign_id")]),
               E("campaign_name", "cm.campaign_name", "str", "", [("cm", "campaign_name")]),
               E("channel", "cm.channel", "str", "cat:channel", [("cm", "channel")]),
               E("region", "cm.region", "str", "cat:region", [("cm", "region")]),
               E("spend_usd", "r.spend_usd", "dec", "money", [("r", "spend_usd")]),
               E("clicks", "r.clicks", "int", "qty", [("r", "clicks")]),
               E("n_conversions", "r.n_conversions", "int", "count", [("r", "n_conversions")]),
               E("revenue", "r.revenue", "dec", "money", [("r", "revenue")]),
           ], sites=[site("wrong_join_key", "on r.campaign_id = cm.campaign_id", "on r.clicks = cm.campaign_id",
                          "results joined to campaigns on the click count")])
    p.aggregate("int_campaign_first_spend", "intermediate", "int_spend", ["campaign_id"], [
        E("first_spend_date", "min(spend_date)", "date", "date", ["spend_date"]),
        E("n_spend_rows", "count(*)", "int", "count", []),
    ], description="First spend per campaign, all history (no reporting cutoff).")
    p.select("int_campaign_launches", "intermediate", "int_campaign_first_spend", [
        E("campaign_id", kind="int", role="pk:campaign"),
        E("launch_month", "cast(date_trunc('month', first_spend_date) as date)", "date", "date", ["first_spend_date"]),
        E("n_spend_rows", kind="int", role="count"),
    ])

    p.aggregate("spend_by_channel", "marts", "int_campaign_performance", ["channel"], [
        E("n_campaigns", "count(*)", "int", "count", []),
        E("spend_usd", "sum(spend_usd)", "dec", "money", ["spend_usd"]),
        E("revenue", "sum(revenue)", "dec", "money", ["revenue"]),
    ])
    p.aggregate("campaign_performance", "marts", "int_campaign_performance",
                ["campaign_id", "campaign_name", "channel", "region"], [
        E("spend_usd", "sum(spend_usd)", "dec", "money", ["spend_usd"]),
        E("n_conversions", "sum(n_conversions)", "int", "count", ["n_conversions"]),
        E("revenue", "sum(revenue)", "dec", "money", ["revenue"]),
    ])
    p.aggregate("region_summary", "marts", "campaign_performance", ["region"], [
        E("n_campaigns", "count(*)", "int", "count", []),
        E("spend_usd", "sum(spend_usd)", "dec", "money", ["spend_usd"]),
        E("revenue", "sum(revenue)", "dec", "money", ["revenue"]),
    ])
    p.aggregate("daily_spend", "marts", "int_spend_recent", ["spend_date", "platform"], [
        E("spend_usd", "sum(spend_usd)", "dec", "money", ["spend_usd"]),
        E("impressions", "sum(impressions)", "int", "qty", ["impressions"]),
    ])
    p.aggregate("conversions_daily", "marts", "int_conversions_valued", ["conversion_date"], [
        E("n_conversions", "count(*)", "int", "count", []),
        E("revenue", "sum(revenue_attributed)", "dec", "money", ["revenue_attributed"]),
    ])
    p.aggregate("launch_cohorts", "marts", "int_campaign_launches", ["launch_month"], [
        E("n_campaigns", "count(*)", "int", "count", []),
        E("n_spend_rows", "sum(n_spend_rows)", "int", "count", ["n_spend_rows"]),
    ])

    T = p.schema_tests
    T += [SchemaTest("spend_by_channel", "channel", "unique"), SchemaTest("spend_by_channel", "channel", "accepted_values", CHANNELS),
          SchemaTest("spend_by_channel", "revenue", "not_null"),
          SchemaTest("campaign_performance", "campaign_id", "unique"), SchemaTest("campaign_performance", "channel", "not_null"),
          SchemaTest("region_summary", "region", "not_null"),
          SchemaTest("region_summary", "region", "accepted_values", REGIONS + ["GLOBAL"]),
          SchemaTest("daily_spend", "spend_usd", "not_null"), SchemaTest("daily_spend", "platform", "accepted_values", ["google", "meta"]),
          SchemaTest("int_campaign_spend", "campaign_id", "unique"), SchemaTest("stg_conversions", "conversion_id", "unique")]
    p.singular_tests.append(SingularTest(
        "assert_channel_spend_reconciles",
        f"-- all spend in the reporting window must be attributed to exactly one channel\n"
        f"select 1\nfrom (select sum(spend_usd) as a from {ref('spend_by_channel')}) as c,\n"
        f"     (select sum(spend_usd) as b from {ref('int_spend_recent')}) as s\n"
        f"where abs(coalesce(c.a, 0) - coalesce(s.b, 0)) > 0.01\n"))
    return p


def make_shift(rng: random.Random) -> dict:
    """Real change for false alarms: one region's campaigns were partly paused after a date."""
    return dict(region=rng.choice(REGIONS), after=rng.choice(["2024-08-05", "2024-09-02"]), drop=round(rng.uniform(0.2, 0.4), 2))


def filler_config(spec):
    from lineagerl.generator.filler import Anchor, Dim, FillerConfig
    anchors = [
        Anchor("int_spend_usd", "spend", "spend_date",
               [Dim("campaign_id", "stg_campaigns", "campaign_id", ["channel", "region"])]),
        Anchor("int_spend_recent", "recent_spend", "spend_date",
               [Dim("campaign_id", "stg_campaigns", "campaign_id", ["objective"])]),
        Anchor("int_campaign_performance", "campaigns", None),
        Anchor("int_conversions_valued", "conversions", "conversion_date",
               [Dim("campaign_id", "stg_campaigns", "campaign_id", ["channel"])]),
    ]
    return FillerConfig(anchors=[a for a in anchors if a.model in spec.models],
                        boundary_dates=CUTOFFS + [YEAR_START.isoformat()], money_thresholds=[100, 500, 1000, 5000, 20000], entity="campaign_id",
                        recipe_weights={"trend": 2.5, "cohort": 1, "funnel": 1.5, "mix": 1.5, "unit_economics": 3, "chain": 1})
