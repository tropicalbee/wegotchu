UNWIND $changed AS a
UNWIND $effective AS b
OPTIONAL MATCH (:Commitment {id: a.id})-[:AT]->(la:Location)
OPTIONAL MATCH (:Commitment {id: b.id})-[:AT]->(lb:Location)
OPTIONAL MATCH (la)-[ab:TRAVEL]->(lb)
OPTIONAL MATCH (lb)-[ba:TRAVEL]->(la)
WITH a, b, coalesce(ab.minutes, 0) AS ab_minutes, coalesce(ba.minutes, 0) AS ba_minutes
WHERE a.id <> b.id AND a.owner_id = b.owner_id
  AND ((datetime(a.start) < datetime(b.end) AND datetime(b.start) < datetime(a.end))
    OR (datetime(a.end) <= datetime(b.start) AND duration.between(datetime(a.end), datetime(b.start)).minutes < ab_minutes)
    OR (datetime(b.end) <= datetime(a.start) AND duration.between(datetime(b.end), datetime(a.start)).minutes < ba_minutes))
RETURN DISTINCT b.id AS commitment_id, b.owner_id AS person_id
