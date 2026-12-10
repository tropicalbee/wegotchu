MATCH (p:Person)-[:ATTENDS]->(c:Commitment)
OPTIONAL MATCH (c)-[:FOR]->(d:Person)
RETURN p.name AS person, c.title AS commitment, c.start AS start,
       collect(d.name) AS dependents
ORDER BY person, start, commitment
