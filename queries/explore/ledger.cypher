// "Today" is the household's latest recorded day: the newest cover or the newest run, whichever is later.
// A plan applied for a future day (the seed day) therefore counts, instead of falling outside the window.
OPTIONAL MATCH ()-[seen:COVERED_FOR]->()
WITH max(seen.date) AS last_cover
OPTIONAL MATCH (r:Run)
WITH last_cover, max(date(r.started_at)) AS last_run
WITH CASE
       WHEN last_cover IS NULL THEN coalesce(last_run, date())
       WHEN last_run IS NULL OR last_cover > last_run THEN last_cover
       ELSE last_run
     END AS today
MATCH (p:Person)
OPTIONAL MATCH (p)-[c:COVERED_FOR]->(:Person)
WHERE c.date <= today AND duration.inDays(c.date, today).days <= 28
RETURN p.name AS person, count(c) AS covers,
       coalesce(sum(c.cost * 2.0 ^ (-duration.inDays(c.date, today).days / 14.0)), 0.0) AS decayed_load
ORDER BY covers DESC, decayed_load DESC, person
