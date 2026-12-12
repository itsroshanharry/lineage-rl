from lineagerl.generator.domains import ad_spend, ecommerce, saas_billing

TEMPLATES = {m.DOMAIN: m for m in (ecommerce, saas_billing, ad_spend)}
