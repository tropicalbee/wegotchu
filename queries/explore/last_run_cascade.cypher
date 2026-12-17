MATCH (r:Run)
WHERE ($run_id IS NULL AND r.mode = 'graph') OR r.id = $run_id
WITH r ORDER BY r.started_at DESC LIMIT 1
MATCH (r)-[b:BROKE]->(c)
WHERE c:Commitment OR c:RemovedCommitment
RETURN r.id AS run_id, b.hop AS hop, c.title AS commitment, b.reason AS reason
ORDER BY hop, commitment
