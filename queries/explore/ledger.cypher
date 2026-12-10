OPTIONAL MATCH (r:Run)
WITH r ORDER BY r.started_at DESC LIMIT 1
WITH coalesce(date(r.started_at), date()) AS today
MATCH (p:Person)
OPTIONAL MATCH (p)-[c:COVERED_FOR]->(:Person)
WHERE c.date <= today AND duration.inDays(c.date, today).days <= 28
RETURN p.name AS person, count(c) AS covers,
       coalesce(sum(c.cost * 2.0 ^ (-duration.inDays(c.date, today).days / 14.0)), 0.0) AS decayed_load
ORDER BY covers DESC, decayed_load DESC, person
