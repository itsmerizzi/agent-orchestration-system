# Database connection pool exhausted

Symptoms: 5xx error rate above 5%, "timeout acquiring database connection", connection pool at 90% or more, the database close to max_connections.

Steps:
1. Check the pool usage and the database max_connections in the logs of both the API and the database.
2. Look for a recent deploy or feature flag that adds queries per request; disable the flag first, it is the cheapest fix.
3. If the pool stays full, roll back the last deploy. A restart only helps for a few minutes.
4. Afterwards, raise the pool size only together with the database max_connections.

Services with the critical tier need a human to approve a restart or rollback.
