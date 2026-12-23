// Would someone who cannot manage alone be left without help? That is a child, or an adult who
// cannot drive, whose event (this one, or one that hangs on it) needs somebody to do it.
MATCH (n:Commitment {id: $id})
OPTIONAL MATCH (d:Commitment)-[:DEPENDS_ON]->(n)
WITH n, collect(d) AS hanging
UNWIND [n] + hanging AS e
MATCH (e)-[:REQUIRES]->(:Person)
MATCH (p:Person)
WHERE (p.id = e.owner_id OR (e)-[:FOR]->(p)) AND (p.is_dependent = true OR p.can_drive = false)
RETURN DISTINCT p.id AS id
