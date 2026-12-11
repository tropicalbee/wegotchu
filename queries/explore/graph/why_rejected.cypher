// Why a plan was turned down, as a graph: the last run's plans and what each one was rejected for or broke.
MATCH (r:Run)
WHERE ($run_id IS NULL AND r.mode = 'graph') OR r.id = $run_id
WITH r ORDER BY r.started_at DESC LIMIT 1
MATCH (r)-[pr:PROPOSED]->(p:Plan)-[why:REJECTED_FOR|VIOLATES]->(x)
RETURN r, pr, p, why, x
LIMIT 50
