# Performance study

What was measured, how, what the bottleneck was, what changed, and what the
numbers do **not** say.

> **Scope.** The main study ran on **PostgreSQL 16 in docker compose with
> 50,000 incidents on the author's local machine** (details under
> [Environment](#environment)). The public Render demo runs **SQLite with a
> 50-incident demo seed** on a small shared instance; none of the Postgres
> numbers describe it. A short [SQLite benchmark](#sqlite-benchmark-50-incidents)
> covers that configuration on the same local machine, which is still not
> Render's hardware.

## Summary

- **Bottleneck:** `GET /api/v1/incidents?q=` (search). Its filter is
  `title ILIKE '%term%' OR description ILIKE '%term%'`; a leading wildcard
  cannot use a btree index, so each search read all 50,000 rows twice (a
  count query and a page query), about 90-125 ms per query.
- **Change:** migration `0002_search_trgm_indexes` adds `pg_trgm` GIN indexes
  on both columns (PostgreSQL only), and the compose Postgres runs with
  `random_page_cost=1.1`. Both parts were needed: see
  [why the planner setting](#why-the-planner-setting).
- **Result** (interleaved runs, 3 per configuration, median and range):

  | | search p50 | search p95 | all requests p95 |
  |---|---|---|---|
  | before (no index, `random_page_cost` 4) | 428 ms (423-544) | 637 ms (539-750) | 433 ms (425-552) |
  | after (trigram indexes, 1.1) | **120 ms (81-126)** | **189 ms (156-191)** | **187 ms (158-194)** |

- **Costs:** +21.6 MB of index on 50,000 rows (the `incidents` table's total
  size about doubles), bulk inserts about 5x and bulk updates about 4x slower
  per row (still well under a millisecond per row), and no help for search
  terms shorter than 3 characters. Details under [Trade-offs](#trade-offs).

## Environment

| | |
|---|---|
| Host | Windows 11 laptop, Docker Desktop; the Linux VM exposes 12 vCPUs and 7.8 GB RAM to containers |
| Database | `postgres:16-alpine` (PostgreSQL 16.16), compose defaults: `shared_buffers` 128 MB, `work_mem` 4 MB |
| API | the repository's `backend/Dockerfile` (Python 3.12), **one** uvicorn process, sync endpoints, SQLAlchemy's default pool (5 + 10 overflow), `METRICS_ENABLED=true`, `E2E_MODE=1`, rate limits off (`docker-compose.test.yml`) |
| Load generator | `scripts/load_test.py` on the same host (Python 3.15, httpx), so it competes with the stack for CPU |
| Data | `python -m app.seed --large --reset` (seed 1337): 50,000 incidents and 110,001 notes, table compacted with `VACUUM FULL ANALYZE` before measuring |

The load generator, the API and the database share one machine, and laptop
timings drift (thermal limits, background work): one configuration's detail
p50 varied from 45 to 80 ms between rounds. Comparisons below are therefore
**interleaved** (see [Method](#method)) and reported as median and range,
never as a single run.

## Tools

All in the repository; none is needed by the app at run time.

| Tool | What it does |
|---|---|
| `GET /metrics` (`METRICS_ENABLED=true`) | Prometheus counters and histograms: requests by route template and status, LLM calls, rate-limit rejections, DB query time by operation |
| `scripts/analyze_logs.py` | p50/p95/p99 per route, status breakdown, slowest requests with request IDs, LLM stats and anomaly windows from the API's JSON logs |
| `scripts/load_test.py` | closed-loop virtual users with a realistic action mix (below); per-action p50/p95/p99, optional JSON |
| `scripts/explain_queries.py` | prints `EXPLAIN (ANALYZE, BUFFERS)` for the list, search, stats and notes queries, built by the API's own query builder |
| `python -m app.seed --large` | bulk-inserts the 50,000-incident dataset |

### Workload

10 virtual users, each picks an action by weight, waits for the response,
thinks for 0-100 ms and repeats, for 60 s per run (`--users 10 --think 0.1
--seed 7`). Insights use the offline mock provider, so no LLM is called.

| action | weight | action | weight |
|---|---|---|---|
| list, first page | 25% | detail with notes | 20% |
| list with one filter | 15% | stats | 10% |
| search (`q=`, terms of 5-11 characters) | 10% | add a note | 8% |
| generate an insight (mock) | 5% | patch severity | 4% |
| report an incident | 3% | | |

### Reproducing

```bash
METRICS_ENABLED=true docker compose -p beacon-e2e -f docker-compose.yml -f docker-compose.test.yml up -d --build --wait
docker compose -p beacon-e2e exec -T api python -m app.seed --large --reset
backend/.venv/Scripts/python.exe scripts/load_test.py --duration 60 --users 10 --json run.json
docker compose -p beacon-e2e logs --no-log-prefix api | backend/.venv/Scripts/python.exe scripts/analyze_logs.py
backend/.venv/Scripts/python.exe scripts/explain_queries.py \
  | docker compose -p beacon-e2e exec -T db psql -U incident -d incident_tracker
```

## Finding the bottleneck

**Logs.** In the baseline, the analyzer's slowest requests were all on the
list route (search shares it), and that route's p95 was six times detail's.
One baseline run:

```text
  method  route                            count    p50    p95    p99    max
  GET     /api/v1/incidents                 1806   71.7  468.8  619.8  792.4
  GET     /api/v1/incidents/{id}             692   37.0   79.9  102.4  172.1
  ...
  request_id  route              method  status     ms
  load-4-13   /api/v1/incidents     GET     200  792.4
  load-8-22   /api/v1/incidents     GET     200  764.4
```

**Load test.** Split by action, the slow requests were the searches: p50
428 ms against 48 ms for an incident's detail page in the same runs.

**Metrics.** In an early exploratory run (before the service names in the
load test were corrected), `beacon_db_query_duration_seconds` for `select`
summed to 262 s, against 355 s of `beacon_http_request_duration_seconds` for
the list, stats and detail routes together: most of the read time was spent
waiting on the database.

**EXPLAIN.** Every search query was a sequential scan of the whole table,
whatever the term, including terms that match nothing:

```text
=== search: q=timeout: count
   ->  Seq Scan on incidents (actual time=0.030..193.542 rows=6667 loops=1)
         Rows Removed by Filter: 43333
```

The list, filter, stats and notes queries were all index-served or cheap
(0.1-22 ms) and are not the problem at this size.

## The change

1. **`backend/alembic/versions/0002_search_trgm_indexes.py`.** On PostgreSQL:
   `CREATE EXTENSION IF NOT EXISTS pg_trgm`, then
   `CREATE INDEX ... USING gin (title gin_trgm_ops)` and the same for
   `description`. The downgrade drops both indexes (the extension stays,
   since other objects may use it). On SQLite it returns immediately; a unit
   test checks that no index is created, and a PostgreSQL test (run by the CI
   migrations job) checks that both exist and the search plan uses them.
   Building both indexes on 50,000 rows took 4.0 s.
2. **`random_page_cost=1.1`** on the `postgres` command line in
   `docker-compose.yml` and `docker-compose.prod.yml`.

The search query itself is unchanged.

### Why the planner setting

With the indexes alone, results were inconsistent. Right after
`VACUUM FULL ANALYZE` the planner used them, but after a few hundred writes it
went back to sequential scans for the common terms. The load-test terms each
match 7-20% of rows, so for an `OR` across two columns the estimated costs of
the two plans are close. Sampled with the default `random_page_cost` of 4,
after load, on the same table:

| `random_page_cost` | plans for the 7 load-test terms | time per query |
|---|---|---|
| 4 | 6 sequential scans, 1 index | 146-241 ms (index: 3-13 ms) |
| 1.1 | 7 index | 4-44 ms |

The default of 4 assumes a random read costs four sequential ones, which
suits spinning disks. Here the table (17 MB) is cached, and 1.1 is the
value commonly used for SSDs and cached data. Why the plan drifts under writes was **not
verified**. A likely factor is the GIN pending list (`fastupdate`), which
holds new entries until vacuum and raises the planner's cost estimate for the
index.

## Results

### Method

One seeded and compacted database, no API restarts. Four configurations, each
run once per round for 3 rounds in a rotated order, so that drift affects
every configuration alike. Indexes were toggled with `alembic upgrade` and
`alembic downgrade`, and the planner setting with `ALTER SYSTEM` and
`pg_reload_conf()`. Each configuration was checked before its run. The runs
added 1,321 incidents (50,000 to 51,321, 2.6%).

### Request latency (ms, median of 3 runs, range in brackets)

| configuration | search p50 | search p95 | detail p50 | list p50 | all p50 | all p95 | req/s |
|---|---|---|---|---|---|---|---|
| no index, `random_page_cost` 4 (**before**) | 428 (423-544) | 637 (539-750) | 48 (45-62) | 80 (77-106) | 76 (71-97) | 433 (425-552) | 57.6 (49.0-60.7) |
| trigram indexes, 4 | 264 (262-288) | 469 (416-624) | 44 (39-58) | 75 (68-96) | 70 (63-88) | 272 (271-319) | 68.3 (59.6-73.2) |
| trigram indexes, 1.1 (**after**) | 120 (81-126) | 189 (156-191) | 69 (45-80) | 104 (73-116) | 97 (69-108) | 187 (158-194) | 62.3 (58.7-74.9) |
| no index, 1.1 | 520 (489-544) | 676 (658-711) | 60 (55-60) | 97 (88-99) | 90 (84-92) | 525 (493-552) | 51.0 (49.0-53.7) |

No run had a 5xx, a 429 or a transport error.

Search p50 divided by detail p50 **in the same run** cancels most drift
between runs:

| configuration | round 1 | round 2 | round 3 |
|---|---|---|---|
| before | 8.85 | 8.73 | 9.44 |
| trigram indexes, 4 | 5.92 | 4.93 | 6.81 |
| after | 1.73 | 1.58 | 1.80 |
| no index, 1.1 | 8.71 | 9.01 | 8.91 |

**Reading it.** Search got 3.6x faster at p50 and 3.4x at p95, and the tail of
all traffic (p95 433 to 187 ms) followed, because search was the tail. The
indexes alone gave part of the gain; the planner setting alone gave none.

The non-search columns for "after" look worse (detail 69 against 48 ms), but
that difference is run-to-run noise rather than an effect of the change. The
same configuration's detail p50 ranged from 45 to 80 ms; in round 3 "after"
matched "before" on detail p50 (44.8 ms each) and had the highest throughput
of any run (74.9 req/s); and `EXPLAIN` of the non-search queries showed equivalent times
at both settings (two plans differed: the `severity=sev1` filter and the notes
lookup switched from bitmap to plain index scans).

### Query level (`EXPLAIN ANALYZE`, median of 3)

On a freshly seeded, compacted table (50,000 rows), before any write probes:

| term (rows matched) | before: count / page | after: count / page |
|---|---|---|
| `timeout` (6,667) | 108.9 / 99.9 ms, seq | 11.3 / 11.2 ms, index |
| `queue` (10,002) | 91.2 / 90.3 ms, seq | 16.3 / 17.6 ms, index |
| `webhook` (6,666) | 91.2 / 102.3 ms, seq | 10.2 / 12.1 ms, index |
| `certificate` (0) | 110.1 / 120.9 ms, seq | 0.5 / 0.6 ms, index |
| no match at all | 123.8 / 114.6 ms, seq | 0.3 / 0.2 ms, index |

After the change, the API's search spends about 20-35 ms in the database
across its two queries. The rest of the 120 ms p50 is in the API process: it
is a single uvicorn process with sync endpoints, and its container used
110-150% CPU when sampled during a run with the indexes in place.

## Trade-offs

### Disk

`pg_relation_size` on 50,000 incidents after `VACUUM FULL`:

| | before | after |
|---|---|---|
| table heap | 17,670,144 B (16.9 MiB) | unchanged |
| `ix_incidents_title_trgm` | none | 8,396,800 B (8.0 MiB) |
| `ix_incidents_description_trgm` | none | 13,205,504 B (12.6 MiB) |
| all indexes on `incidents` | 4,235,264 B (4.0 MiB) | 25,837,568 B (24.6 MiB) |
| `pg_total_relation_size('incidents')` | 21,913,600 B (20.9 MiB) | 43,515,904 B (41.5 MiB) |

The indexes are larger than the text they index. Descriptions are the
larger column, so they get the larger index.

### Write cost

5,000 rows in one statement, each in a transaction that was rolled back, 5
times per configuration, median (range):

| | before | trigram indexes, 4 | trigram indexes, 1.1 |
|---|---|---|---|
| `INSERT` 5,000 incidents | 45 ms (42-50) | 229 ms (158-239) | 203 ms (173-237) |
| `UPDATE` title and description of 5,000 | 161 ms (116-164) | 666 ms (577-824) | 668 ms (615-691) |

That is roughly 5x for inserts and 4x for updates, or an extra 0.03-0.04 ms per
inserted row and about 0.1 ms per updated row. Under the load test, the
single-row writes (create, patch) showed no change bigger than the noise. Any
update that cannot be done in place (`HOT`) adds index entries, and on
`incidents` that includes a severity or status change. With `fastupdate`,
part of the cost is deferred: entries wait in the pending list and are merged
at vacuum or when the list fills, so these numbers may understate the total
cost under a sustained write load.

### Search terms shorter than 3 characters

`pg_trgm` breaks text into three-character pieces, so a pattern of one or
two characters yields no trigram the index can look up. Measured after the
change:

| term (rows matched) | before: count / page | after: count / page | plan after |
|---|---|---|---|
| `db` (0) | 105.5 / 107.5 ms | 97.2 / 102.8 ms | seq |
| `io` (26,667) | 95.7 / 97.6 ms | 89.5 / 97.8 ms | seq |
| `x` (13,334) | 89.7 / 97.5 ms | 95.2 / 97.1 ms | seq |

They cost what every search cost before: no gain and no regression. The API
accepts them. A minimum search length in the UI would avoid the slow path, but
it was not added; it is a product decision.

### The count query

Search runs a count query (for the total) and a page query. After the change
they take about the same time (count 10-16 ms, page 11-18 ms for matching
terms), so the count is about half of search's database time. It is not the
slowest part on its own, and the request's remaining time is outside the
database, so it was left unchanged. If it ever is the problem, the options are
a capped count ("1,000+") or dropping the total from search results.

### Plan stability

The fix depends on the planner choosing the index. The interleaved runs show
it does at `random_page_cost=1.1`. However, a probe taken right after several
rolled-back 5,000-row write batches (a heavily bloated table and pending
list) chose sequential scans even at 1.1. Normal autovacuum keeps that in
check. A table with sustained heavy writes would need monitoring, for example
of search p95 on `/metrics`.

### Privileges and managed PostgreSQL

`CREATE EXTENSION pg_trgm` needs the `CREATE` privilege on the database.
`pg_trgm` is a *trusted* extension since PostgreSQL 13, so no superuser is
needed. Checked on the compose database (where `incident` is a superuser):
a non-superuser that owns a scratch database could create the extension; a
role without `CREATE` on it got
`Must have CREATE privilege on current database to create this extension`.
On a managed PostgreSQL, the migration's role needs `CREATE` on the database
(the owner has it), and the provider must allow `pg_trgm` (most list it among
supported extensions). `random_page_cost` belongs in the provider's parameter
settings, or `ALTER DATABASE ... SET random_page_cost = 1.1`; the compose
`command` line does not apply there.

## SQLite benchmark (50 incidents)

The Render-like configuration on the same laptop: one uvicorn process
(Python 3.15, outside Docker), SQLite file database, mock LLM, metrics off,
rate limits off (all virtual users share one address here), demo seed of 50
incidents and 111 notes. Same workload, 3 runs of 60 s:

| action | p50 ms | p95 ms |
|---|---|---|
| search | 49.5 (48.0-58.9) | 108.4 (104.6-114.1) |
| list | 55.3 (52.2-63.7) | 115.1 (106.1-124.9) |
| detail | 44.8 (41.0-51.4) | 92.6 (88.0-103.7) |
| add a note | 74.8 (72.5-92.7) | 169.3 (148.4-188.2) |
| generate an insight (mock) | 125-126 | 274-289 |
| all requests | 53.8 (51.8-63.5) | 129.5 (124.2-145.5) |

78.6-87.6 requests/s, no errors. At this size search is no slower than the
list, and the trigram migration does nothing on SQLite, so the change does
not affect the demo. Render's free instance has a shared CPU and adds network
latency, so these numbers do not describe it either; they show only that the
demo's configuration has no bottleneck of its own at demo size.

## Limits

- **One machine.** One laptop, one dataset shape, 10 users, 60-second runs.
  The generator shares the CPU with the stack. Absolute numbers will differ
  elsewhere; the before/after ratios are the result.
- **Synthetic data.** The large seed cycles through 60 scenario and region
  combinations, so common terms match thousands of near-identical rows. Real text is more
  varied, and real search terms are usually more selective, which favors the
  index more than this test did.
- **Not tested:** more than 10 users, longer runs, many API workers, the AWS
  compose deployment, a managed PostgreSQL, and the write pending list under
  sustained heavy writes.
- **Discarded runs.** Two earlier sets of sequential before/after runs were
  not used. In the first, the load test filtered on services the seed does
  not create. In the second, every configuration ended up with the indexes,
  because restarting the API reruns `alembic upgrade head`. The interleaved
  study above replaced both.
- **Search relevance** (ranking, typos, stemming) is unchanged and out of
  scope; this change is only about speed.
