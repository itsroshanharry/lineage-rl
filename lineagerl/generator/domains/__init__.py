from lineagerl.generator.domains import ad_spend, ecommerce, logistics, saas_billing

TEMPLATES = {m.DOMAIN: m for m in (ecommerce, saas_billing, ad_spend, logistics)}
TRAIN_TEMPLATES = ["ecommerce", "saas_billing", "ad_spend"]
HELDOUT_TEMPLATES = ["logistics"]  # never in the train split; used by the `test` split
