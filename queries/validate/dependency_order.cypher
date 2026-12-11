MATCH (c:Commitment)-[:DEPENDS_ON]->(b:Commitment)
WHERE b.start > c.start
RETURN 'dependency_order' AS rule, b.title + ' must come before ' + c.title AS message
UNION ALL
MATCH (c:Commitment)-[:DEPENDS_ON]->(b:DroppedCommitment)
RETURN 'dependency_order' AS rule, b.title + ' must come before ' + c.title + ' and cannot be dropped' AS message
