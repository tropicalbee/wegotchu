// Who depends on whom, as a graph: each adult's commitments and the dependents they are for.
MATCH (p:Person)-[a:ATTENDS]->(c:Commitment)-[f:FOR]->(d:Person)
RETURN p, a, c, f, d
LIMIT 50
