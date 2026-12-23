// A last resort cover buys a break: it is owed until somebody else has covered after it.
MATCH (p:Person {id: $pid})-[c:COVERED_FOR {last_resort: true}]->()
OPTIONAL MATCH (o:Person)-[n:COVERED_FOR]->()
WHERE o.id <> $pid AND (n.at > c.at OR (n.at IS NULL AND n.date > c.date))
WITH c, count(n) AS later
WHERE later = 0
RETURN count(c) AS owed
