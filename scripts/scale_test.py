"""Measure Q_A and Q_B at 50 million measurement rows, in the real layout. The basis for DESIGN.md.

    python scripts/scale_test.py [--draws 25000] [--samples 200]

Builds a separate database, helios_scale, from db/*.sql (the same tables, partitions, keys and
indexes as production), fills it with synthetic draws (8,334 patients x 3 draws, one well each,
1,000 analytes x 2 units = 50M rows over 24 monthly partitions), then times each query for
randomly chosen patients and reports p50 and p95. Nothing here touches the helios database.

Loaded with foreign-key checks off (session_replication_role = replica), which only speeds up the
load: the queries run against the same indexes either way. Postgres runs with the container's
defaults (128 MB shared buffers), so every number here is pessimistic for a real server.
"""
import argparse
import random
import statistics
import sys
import time
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from helios import config, queries  # noqa: E402

DB = "helios_scale"

# The Q_B shape we rejected, kept so the comparison can be rerun: one primary-key lookup per
# patient at draw N, instead of one sweep of the analyte index. 76 ms -> 27 ms p95 once draw numbers
# were stored; the sweep (queries.ANALYTE_AT_DRAW) measured 9.5 ms.
LOOKUP = """
WITH everyone AS (
    SELECT d.patient_ref, m.value, m.blank_reason
    FROM assay.measurement m
    JOIN assay.sample s ON s.sample_key = m.sample_key AND s.run_month = m.run_month
    JOIN assay.draw d ON d.draw_key = s.draw_key
    WHERE m.analyte_key = (SELECT analyte_key FROM assay.analyte WHERE analyte_name = %(analyte)s)
      AND m.unit = 'pgML' AND s.passed_qc AND d.draw_number = %(draw)s
), ranked AS (
    SELECT patient_ref, value, blank_reason,
           percent_rank() OVER (ORDER BY value NULLS FIRST) AS percentile, count(*) OVER () AS patients
    FROM everyone
)
SELECT patient_ref, value, blank_reason, round((100 * percentile)::numeric, 1), patients
FROM ranked WHERE patient_ref = %(patient)s
"""


def connect(user="admin", db=DB):
    name, password = config.PG_USERS[user]
    return psycopg.connect(host=config.PG_HOST, port=config.PG_PORT, dbname=db, user=name, password=password,
                           autocommit=True)


def build(draws):
    with connect(db="helios") as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {DB}")
        conn.execute(f"CREATE DATABASE {DB}")
    with connect() as conn:
        for path in sorted((ROOT / "db").glob("*.sql")):
            conn.execute(path.read_text())
        conn.execute("SET session_replication_role = replica")
        patients = draws // 3
        conn.execute("""
            INSERT INTO assay.analyte
            SELECT g, 'A' || lpad(g::text, 4, '0'), 'P' || g, 'G' || g, 50000, 1, 40000, 1
            FROM generate_series(1, 1000) g;
            INSERT INTO assay.delivery
            SELECT 'LAB-01', 'D-' || to_char(m, 'YYYY-MM'), 'landed', NULL, m, NULL, m
            FROM generate_series(date '2026-01-01', date '2027-12-01', interval '1 month') m;
            INSERT INTO assay.plate
            SELECT 'PL-' || to_char(m, 'YYYY-MM'), 'LAB-01', 'D-' || to_char(m, 'YYYY-MM'), 'LOT-A', m
            FROM generate_series(date '2026-01-01', date '2027-12-01', interval '1 month') m;
        """)
        conn.execute("""
            INSERT INTO assay.patient
            SELECT 'SP-' || lpad(p::text, 6, '0'), 'C-' || (p % 3), CASE WHEN p % 2 = 0 THEN 'F' ELSE 'M' END
            FROM generate_series(1, {n}) p;
            -- three draws per patient, four months apart, starting in one of the first 16 months (by a hash
            -- of the patient, so every month's partition gets a share)
            INSERT INTO assay.draw (patient_ref, clinic_id, drawn_at, received_at, hemolysis_index,
                                    age_at_draw, age_unconfirmed, age_sources, draw_number)
            SELECT p.patient_ref, p.clinic_id, d.at, d.at + interval '1 day', 0.1, 50, false, '{}', d.n
            FROM assay.patient p,
                 LATERAL (SELECT date '2026-01-01' + (abs(hashtext(p.patient_ref)) % 16) * interval '1 month' AS start) s,
                 LATERAL (SELECT s.start + k * interval '4 months' + interval '10 hours' AS at, k + 1 AS n
                          FROM generate_series(0, 2) k) d;
            INSERT INTO assay.sample (lab_id, delivery_id, sample_id, plate_id, well, kind, draw_key,
                                      reference_material_id, passed_qc, qc_comment, run_month)
            SELECT 'LAB-01', 'D-' || to_char(drawn_at, 'YYYY-MM'), 'S' || draw_key,
                   'PL-' || to_char(drawn_at, 'YYYY-MM'), 'W' || draw_key, 'patient', draw_key, NULL, true, NULL,
                   date_trunc('month', drawn_at)::date
            FROM assay.draw;
        """.replace("{n}", str(int(patients))))
        months = [m for (m,) in conn.execute("SELECT DISTINCT run_month FROM assay.sample ORDER BY 1")]
        total, started = 0, time.perf_counter()
        for month in months:
            t = time.perf_counter()
            rows = conn.execute("""
                INSERT INTO assay.measurement
                SELECT s.sample_key, s.run_month, a, u, v, NULL, false, false
                FROM assay.sample s, generate_series(1, 1000) a, unnest('{SIG,pgML}'::assay.unit[]) u,
                     LATERAL (SELECT exp(random() * 8) AS v) val
                WHERE s.run_month = %s
            """, (month,)).rowcount
            total += rows
            print(f"  {month:%Y-%m}: {rows:>10,} rows in {time.perf_counter() - t:5.1f}s", flush=True)
        seconds = time.perf_counter() - started
        print(f"loaded {total:,} rows in {seconds:.0f}s ({total / seconds:,.0f} rows/s, INSERT...SELECT "
              f"with both indexes live)", flush=True)
        t = time.perf_counter()
        conn.execute("VACUUM ANALYZE")
        print(f"vacuum analyze {time.perf_counter() - t:.0f}s", flush=True)
        size = conn.execute("""SELECT pg_size_pretty(sum(pg_total_relation_size(inhrelid))) FROM pg_inherits
                               WHERE inhparent = 'assay.measurement'::regclass""").fetchone()[0]
        print(f"measurement table and indexes: {size}", flush=True)


def timed(conn, fn, *args):
    t = time.perf_counter()
    fn(conn, *args)
    return 1000 * (time.perf_counter() - t)


def measure(samples):
    rng = random.Random(0)
    with connect("model") as conn:
        patients = [p for (p,) in conn.execute("SELECT patient_ref FROM assay.patient")]
        rows = conn.execute("SELECT count(*) FROM assay.measurement").fetchone()[0]
        print(f"\n{rows:,} measurement rows, {len(patients):,} patients")
        for name, run in (
            ("Q_A one patient's full history", lambda: timed(conn, queries.patient_history, rng.choice(patients))),
            ("Q_B one analyte at draw N, with a patient's percentile",
             lambda: timed(conn, queries.analyte_at_draw, f"A{rng.randint(1, 1000):04d}", rng.randint(1, 3),
                           rng.choice(patients))),
            ("Q_B rejected: one lookup per patient",
             lambda: timed(conn, lambda c, *a: c.execute(LOOKUP, dict(zip(("analyte", "draw", "patient"), a))).fetchone(),
                           f"A{rng.randint(1, 1000):04d}", rng.randint(1, 3), rng.choice(patients))),
        ):
            first = run()                                  # nearest to a cold cache
            ms = sorted(run() for _ in range(samples))
            p95 = ms[int(0.95 * len(ms)) - 1]
            print(f"{name}: first {first:.0f} ms, p50 {statistics.median(ms):.1f} ms, p95 {p95:.1f} ms "
                  f"({samples} random runs)")
        for label, sql, args in (("Q_A plan", queries.PATIENT_HISTORY, {"patient": patients[0], "model": "age-v1"}),
                                 ("Q_B plan", queries.ANALYTE_AT_DRAW,
                                  {"analyte": "A0500", "draw": 2, "patient": patients[0]}),
                                 ("Q_B rejected plan", LOOKUP,
                                  {"analyte": "A0500", "draw": 2, "patient": patients[0]})):
            plan = conn.execute("EXPLAIN (ANALYZE, BUFFERS, SUMMARY) " + sql, args).fetchall()
            print(f"\n{label}:\n" + "\n".join(r[0] for r in plan))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--draws", type=int, default=25_002)
    ap.add_argument("--samples", type=int, default=200)
    ap.add_argument("--measure-only", action="store_true")
    a = ap.parse_args()
    if not a.measure_only:
        build(a.draws)
    measure(a.samples)
