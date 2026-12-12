from lineagerl.generator.domains import ecommerce, saas_billing

TEMPLATES = {m.DOMAIN: m for m in (ecommerce, saas_billing)}
