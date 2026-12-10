MATCH (p:Person {id: $pid})-[c:COVERED_FOR]->()
WHERE c.date <= date($today)
RETURN coalesce(sum(c.cost * 2.0 ^ (-duration.inDays(c.date, date($today)).days / $half_life)), 0.0) AS load
