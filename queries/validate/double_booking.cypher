MATCH (a:Commitment), (b:Commitment)
WHERE a.id < b.id AND a.owner_id = b.owner_id
WITH a, b
MATCH (p:Person)
WHERE p.id = a.owner_id
OPTIONAL MATCH (a)-[:AT]->(al:Location)
OPTIONAL MATCH (b)-[:AT]->(bl:Location)
OPTIONAL MATCH (al)-[ab:TRAVEL]->(bl)
OPTIONAL MATCH (bl)-[ba:TRAVEL]->(al)
WITH a, b, p,
  CASE WHEN al IS NULL OR bl IS NULL OR al.id = bl.id THEN 0
       ELSE coalesce(ab.minutes, $unknown_travel_minutes) END AS ab_minutes,
  CASE WHEN al IS NULL OR bl IS NULL OR al.id = bl.id THEN 0
       ELSE coalesce(ba.minutes, $unknown_travel_minutes) END AS ba_minutes
WHERE (a.start < b.end AND b.start < a.end)
   OR (a.end <= b.start AND duration.between(a.end, b.start).minutes < ab_minutes)
   OR (b.end <= a.start AND duration.between(b.end, a.start).minutes < ba_minutes)
RETURN 'double_booking' AS rule, p.name + ': ' + a.title + ' conflicts with ' + b.title AS message
