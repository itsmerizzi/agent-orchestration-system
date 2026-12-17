# Database near max_connections

Symptoms: "max_connections nearly reached", slow queries, many idle connections held by clients.

Steps:
1. List connections by client and find the largest holders.
2. Kill idle-in-transaction sessions older than 10 minutes.
3. Check slow queries; a slow query keeps connections busy and makes clients open more.
4. Never restart a critical database during business hours without approval from the data team.
