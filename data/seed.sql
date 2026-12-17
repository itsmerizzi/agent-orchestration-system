-- Fictional data for incident triage demos. Nothing here is real.
CREATE TABLE services (
    name   text PRIMARY KEY,
    tier   text NOT NULL,        -- critical | standard
    status text NOT NULL,        -- healthy | degraded | down
    owner  text NOT NULL,
    last_deploy timestamptz NOT NULL
);

CREATE TABLE alerts (
    id       integer PRIMARY KEY,
    service  text NOT NULL REFERENCES services(name),
    severity text NOT NULL,
    summary  text NOT NULL,
    status   text NOT NULL,      -- firing | resolved
    fired_at timestamptz NOT NULL
);

CREATE TABLE logs (
    id      serial PRIMARY KEY,
    service text NOT NULL REFERENCES services(name),
    ts      timestamptz NOT NULL,
    level   text NOT NULL,
    message text NOT NULL
);
CREATE INDEX logs_service_ts ON logs (service, ts DESC);

INSERT INTO services VALUES
 ('checkout-api',  'critical', 'degraded', 'payments-team', '2026-03-10 14:02:00+00'),
 ('payments-db',   'critical', 'healthy',  'data-team',     '2026-02-20 09:00:00+00'),
 ('search-api',    'standard', 'healthy',  'discovery-team','2026-03-08 11:30:00+00'),
 ('email-worker',  'standard', 'down',     'platform-team', '2026-03-09 16:45:00+00');

INSERT INTO alerts VALUES
 (123, 'checkout-api', 'high',   'checkout-api: 5xx error rate above 5% for 10 minutes', 'firing',   '2026-03-10 14:20:00+00'),
 (124, 'email-worker', 'medium', 'email-worker: queue depth above 10000 and no consumers', 'firing', '2026-03-10 13:05:00+00'),
 (125, 'search-api',   'low',    'search-api: p95 latency above 800ms', 'resolved', '2026-03-09 08:15:00+00');

INSERT INTO logs (service, ts, level, message) VALUES
 ('checkout-api', '2026-03-10 14:02:10+00', 'INFO',  'deploy v2.14.0 finished, 6/6 pods ready'),
 ('checkout-api', '2026-03-10 14:09:41+00', 'WARN',  'connection pool to payments-db at 95% (19/20)'),
 ('checkout-api', '2026-03-10 14:12:03+00', 'ERROR', 'timeout acquiring database connection after 5000ms'),
 ('checkout-api', '2026-03-10 14:12:04+00', 'ERROR', 'POST /checkout failed with 500: timeout acquiring database connection'),
 ('checkout-api', '2026-03-10 14:15:30+00', 'ERROR', 'POST /checkout failed with 500: timeout acquiring database connection'),
 ('checkout-api', '2026-03-10 14:18:22+00', 'WARN',  'feature flag new-pricing-engine enabled, makes 3 extra db queries per request'),
 ('payments-db',  '2026-03-10 14:14:00+00', 'WARN',  'max_connections nearly reached: 198/200'),
 ('payments-db',  '2026-03-10 14:16:12+00', 'INFO',  'slow query: SELECT price FROM pricing_rules took 2.3s'),
 ('email-worker', '2026-03-10 12:58:00+00', 'ERROR', 'out of memory, process killed by the kernel'),
 ('email-worker', '2026-03-10 13:00:15+00', 'ERROR', 'CrashLoopBackOff: container restarted 5 times'),
 ('search-api',   '2026-03-09 08:10:00+00', 'WARN',  'index shard 3 rebalancing, latency elevated'),
 ('search-api',   '2026-03-09 08:40:00+00', 'INFO',  'rebalancing finished');
