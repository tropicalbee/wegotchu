MATCH (target:Commitment {id: $commitment_id})
OPTIONAL MATCH (target)-[:AT]->(tl:Location)
MATCH (p:Person)
WHERE p.is_dependent = false AND coalesce(p.guest, false) = false AND ($capability <> 'driver' OR p.can_drive = true)
OPTIONAL MATCH (c:Commitment {owner_id: p.id})
OPTIONAL MATCH (c)-[:AT]->(cl:Location)
OPTIONAL MATCH (cl)-[ct:TRAVEL]->(tl)
OPTIONAL MATCH (tl)-[tc:TRAVEL]->(cl)
WITH p, target, c, coalesce(ct.minutes, 0) AS to_minutes, coalesce(tc.minutes, 0) AS from_minutes
RETURN p.id AS person_id, c.id AS commitment_id, c.end AS end, target.start AS target_start,
       to_minutes,
       CASE WHEN c.id <> target.id AND
         ((c.start < target.end AND target.start < c.end)
          OR (c.end <= target.start AND duration.between(c.end, target.start).minutes < to_minutes)
          OR (target.end <= c.start AND duration.between(target.end, c.start).minutes < from_minutes))
       THEN true ELSE false END AS conflicts
