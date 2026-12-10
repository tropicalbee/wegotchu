UNWIND $broken AS broken
UNWIND $effective AS target
MATCH (b:Commitment {id: broken.commitment_id}), (c:Commitment {id: target.id})
MATCH (c)-[:REQUIRES]->(p:Person {id: broken.person_id})
WHERE c.id <> b.id AND datetime(target.start) < datetime(broken.end) AND datetime(broken.start) < datetime(target.end)
RETURN DISTINCT c.id AS commitment_id, target.owner_id AS person_id, 'unfulfilled_requirement' AS reason
UNION
UNWIND $broken AS broken
UNWIND $effective AS target
MATCH (b:Commitment {id: broken.commitment_id})<-[:DEPENDS_ON]-(c:Commitment {id: target.id})
RETURN DISTINCT c.id AS commitment_id, target.owner_id AS person_id, 'dependency_broken' AS reason
