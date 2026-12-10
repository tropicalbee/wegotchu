MATCH (c:Commitment)-[:FOR]->(d:Person {is_dependent: true})
OPTIONAL MATCH (c)-[:REQUIRES]->(p:Person)
OPTIONAL MATCH (other:Commitment {owner_id: p.id})
OPTIONAL MATCH (other)-[:AT]->(ol:Location)
OPTIONAL MATCH (c)-[:AT]->(cl:Location)
OPTIONAL MATCH (ol)-[oc:TRAVEL]->(cl)
OPTIONAL MATCH (cl)-[co:TRAVEL]->(ol)
WITH c, d, p, other,
  CASE WHEN ol IS NULL OR cl IS NULL OR ol.id = cl.id THEN 0
       ELSE coalesce(oc.minutes, $unknown_travel_minutes) END AS to_minutes,
  CASE WHEN ol IS NULL OR cl IS NULL OR ol.id = cl.id THEN 0
       ELSE coalesce(co.minutes, $unknown_travel_minutes) END AS from_minutes
WHERE other IS NULL OR (other.id <> c.id AND NOT (c)-[:DEPENDS_ON]->(other) AND (
  (other.start < c.end AND c.start < other.end)
  OR (other.end <= c.start AND duration.between(other.end, c.start).minutes < to_minutes)
  OR (c.end <= other.start AND duration.between(c.end, other.start).minutes < from_minutes)
))
WITH c, d, p, collect(other) AS conflicts
WHERE p IS NULL OR size(conflicts) > 0
RETURN 'unattended_dependent' AS rule, d.name + ' is unattended for ' + c.title AS message
UNION ALL
MATCH (c:DroppedCommitment)-[:FOR]->(d:Person {is_dependent: true})
OPTIONAL MATCH (alternate:Commitment)-[:FOR]->(d)
WHERE alternate.start <= datetime(c.orig_start) AND alternate.end >= datetime(c.orig_end)
OPTIONAL MATCH (alternate)-[:REQUIRES]->(cover:Person)
WITH c, d, collect(cover) AS covers
WHERE size(covers) = 0
RETURN 'unattended_dependent' AS rule, d.name + ' is unattended for dropped ' + c.title AS message
