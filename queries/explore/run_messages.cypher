MATCH (r:Run)
WHERE ($run_id IS NULL AND r.mode = 'graph') OR r.id = $run_id
WITH r ORDER BY r.started_at DESC LIMIT 1
MATCH (r)-[:HAS_MESSAGE]->(m:Message)
RETURN r.id AS run_id, m.ts AS ts, m.from_agent AS from_agent,
       m.to_agent AS to_agent, m.kind AS kind, m.public_text AS public_text
ORDER BY ts
