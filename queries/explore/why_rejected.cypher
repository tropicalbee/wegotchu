MATCH (r:Run)
WHERE ($run_id IS NULL AND r.mode = 'graph') OR r.id = $run_id
WITH r ORDER BY r.started_at DESC LIMIT 1
MATCH (r)-[:PROPOSED]->(p:Plan)
OPTIONAL MATCH (p)-[rejection:REJECTED_FOR]->(person:Person)
OPTIONAL MATCH (p)-[:VIOLATES]->(v:Violation)
WITH p, rejection, person, v
WHERE rejection IS NOT NULL OR v IS NOT NULL
RETURN p.id AS plan_id, rejection.reason AS reason, v.rule AS rule,
       v.message AS message, person.name AS person
ORDER BY plan_id, person, rule
