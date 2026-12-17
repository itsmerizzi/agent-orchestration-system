# Search latency high during shard rebalancing

Symptoms: p95 latency above 800ms on the search service, "index shard rebalancing" in the logs.

Steps:
1. Confirm a rebalance is running; latency is expected to be elevated until it finishes.
2. Do not restart nodes during a rebalance, it restarts the process.
3. If it lasts more than one hour, scale up the search nodes and page the discovery team.
