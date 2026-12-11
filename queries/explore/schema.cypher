MATCH (n)
UNWIND labels(n) AS label
RETURN label AS kind, count(*) AS count
ORDER BY count DESC, kind
