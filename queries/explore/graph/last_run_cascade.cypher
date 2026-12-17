// The last fix, as a graph: the disruption, the run it started and every commitment it broke.
MATCH (r:Run)
WHERE ($run_id IS NULL AND r.mode = 'graph') OR r.id = $run_id
WITH r ORDER BY r.started_at DESC LIMIT 1
MATCH (r)-[t:TRIGGERED_BY]->(d:Disruption)
MATCH (r)-[b:BROKE]->(c)
WHERE c:Commitment OR c:RemovedCommitment
RETURN r, t, d, b, c
LIMIT 50
