UNWIND $broken AS broken
MATCH (c:Commitment {id: broken.commitment_id})-[:FOR]->(p:Person {is_dependent: true})
RETURN DISTINCT c.id AS commitment_id, p.id AS person_id
UNION
UNWIND $broken AS broken
UNWIND $effective AS target
MATCH (c:Commitment {id: target.id})-[:FOR]->(p:Person {is_dependent: true})
MATCH (c)-[:REQUIRES]->(:Person {id: broken.person_id})
WHERE datetime(target.start) < datetime(broken.end) AND datetime(broken.start) < datetime(target.end)
RETURN DISTINCT c.id AS commitment_id, p.id AS person_id
