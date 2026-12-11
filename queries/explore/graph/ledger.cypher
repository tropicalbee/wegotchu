// Who absorbed the most, as a graph: the same 28-day window as the table, one edge per cover,
// from the person who covered to the person they covered for.
OPTIONAL MATCH ()-[seen:COVERED_FOR]->()
WITH max(seen.date) AS last_cover
OPTIONAL MATCH (r:Run)
WITH last_cover, max(date(r.started_at)) AS last_run
WITH CASE
       WHEN last_cover IS NULL THEN coalesce(last_run, date())
       WHEN last_run IS NULL OR last_cover > last_run THEN last_cover
       ELSE last_run
     END AS today
MATCH (a:Person)-[c:COVERED_FOR]->(b:Person)
WHERE c.date <= today AND duration.inDays(c.date, today).days <= 28
RETURN a, c, b
LIMIT 50
