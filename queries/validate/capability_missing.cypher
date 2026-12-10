MATCH (c:Commitment)-[r:REQUIRES]->(p:Person)
WHERE (r.capability = 'driver' AND p.can_drive = false)
   OR (r.capability IN ['supervisor', 'companion'] AND p.is_dependent = true)
RETURN 'capability_missing' AS rule, p.name + ' cannot fulfil ' + r.capability + ' for ' + c.title AS message
