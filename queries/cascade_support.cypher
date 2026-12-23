// What the changed event itself depends on (the ride to an appointment) no longer fits
// when the event gets a new start or is dropped.
UNWIND $effective AS target
MATCH (:Commitment {id: $trigger})-[:DEPENDS_ON]->(s:Commitment {id: target.id})
RETURN DISTINCT s.id AS commitment_id, target.owner_id AS person_id
