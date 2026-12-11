// What is in the graph, as a graph: a sample of every kind of node and how they connect.
MATCH (n)-[r]->(m)
RETURN n, r, m
LIMIT 50
