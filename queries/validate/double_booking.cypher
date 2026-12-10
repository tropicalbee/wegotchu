MATCH (a:Commitment), (b:Commitment)
WHERE a.id < b.id AND a.owner_id = b.owner_id
WITH a, b
MATCH (p:Person)
WHERE p.id = a.owner_id
OPTIONAL MATCH (a)-[:AT]->(al:Location)
OPTIONAL MATCH (b)-[:AT]->(bl:Location)
OPTIONAL MATCH (al)-[ab:TRAVEL]->(bl)
OPTIONAL MATCH (bl)-[ba:TRAVEL]->(al)
WITH a, b, p, coalesce(ab.minutes, 0) AS ab_minutes, coalesce(ba.minutes, 0) AS ba_minutes
WHERE (a.start < b.end AND b.start < a.end)
   OR (a.end <= b.start AND duration.between(a.end, b.start).minutes < ab_minutes)
   OR (b.end <= a.start AND duration.between(b.end, a.start).minutes < ba_minutes)
RETURN 'double_booking' AS rule, p.name + ': ' + a.title + ' conflicts with ' + b.title AS message
