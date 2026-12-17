// What the agents said, as a graph: the last run's messages and the commitments they were about.
MATCH (r:Run)
WHERE ($run_id IS NULL AND r.mode = 'graph') OR r.id = $run_id
WITH r ORDER BY r.started_at DESC LIMIT 1
MATCH (r)-[h:HAS_MESSAGE]->(m:Message)
OPTIONAL MATCH (m)-[ab:ABOUT]->(c) WHERE c:Commitment OR c:RemovedCommitment
RETURN r, h, m, ab, c
LIMIT 50
