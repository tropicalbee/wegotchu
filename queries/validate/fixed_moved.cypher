MATCH (c:Commitment)
WHERE c.flexibility = 'fixed' AND (c.start <> c.orig_start OR c.end <> c.orig_end)
RETURN 'fixed_moved' AS rule, c.title + ' is fixed and cannot move' AS message
UNION ALL
MATCH (c:DroppedCommitment)
WHERE c.flexibility <> 'droppable'
RETURN 'fixed_moved' AS rule, c.title + ' cannot be dropped' AS message
