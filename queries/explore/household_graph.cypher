// The family as a graph: every person and how they are tied to each other and to their plans.
MATCH (p:Person)-[r:ATTENDS|CARES_FOR|COVERED_FOR]->(x)
RETURN p, r, x
LIMIT 50
