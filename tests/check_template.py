"""Template self-check: the core builds and passes its tests on 3 data seeds, and every fault site
builds without a compile error and changes its own table plus a mart or a test.
Usage: python tests/check_template.py TEMPLATE [structure_seed]"""
import random, sys
from lineagerl.generator import executor as ex
from lineagerl.generator.domains import TEMPLATES
tpl = TEMPLATES[sys.argv[1]]; spec = tpl.build_core(random.Random(int(sys.argv[2]) if len(sys.argv) > 2 else 1))
csv = lambda seed: {s.name: ex.rows_to_csv([c for c, _ in s.cols], tpl.make_data(random.Random(seed))[s.name]) for s in tpl.SEEDS}
ok = True
for seed in (11, 12, 13):
    con = ex.build(spec, csv(seed)); f = ex.run_tests(spec, con); ok &= not f
    print("seed", seed, "failing:", f, {m: con.execute(f'select count(*) from "{m}"').fetchone()[0] for m in spec.marts()})
con = ex.build(spec, csv(11)); types = set()
for name, m in spec.models.items():
    for s in m.sites:
        try:
            rel = ex.build_variant(con, spec, {name: m.sql.replace(s.old, s.new)})
        except ex.BuildError as e:
            ok = False; print("COMPILE ERROR", name, s.fault_type, e); continue
        rc = ex.table_hash(con, rel[name]) != ex.table_hash(con, name)
        marts = [x for x in spec.marts() if ex.table_hash(con, rel[x]) != ex.table_hash(con, x)]
        tests = ex.run_tests(spec, con, rel); good = rc and (marts or tests); ok &= bool(good); types.add(s.fault_type)
        print(f"{'ok ' if good else 'BAD'} {s.fault_type:28s} {name:28s} marts={len(marts)} tests={tests}")
print(len(spec.models), "models,", len(types), "fault types;", "PASS" if ok else "FAIL"); sys.exit(0 if ok else 1)
