CREATE RANGE INDEX `chat_message_ts` FOR (n:`ChatMessage`) ON (n.`ts`);
CREATE VECTOR INDEX `commitment_title` FOR (n:`Commitment`) ON (n.`emb`) WITH [n.`owner_id`] OPTIONS {indexConfig: {`vector.default_search_expansion_factor`: 3.0,`vector.dimensions`: 384,`vector.hnsw.ef_construction`: 100,`vector.hnsw.m`: 16,`vector.quantization.type`: 'BINARY',`vector.similarity_function`: 'COSINE'}};
CREATE CONSTRAINT `constraint_unique_ChatMessage_id` FOR (n:`ChatMessage`) REQUIRE (n.`id`) IS UNIQUE;
CREATE CONSTRAINT `constraint_unique_Commitment_id` FOR (n:`Commitment`) REQUIRE (n.`id`) IS UNIQUE;
CREATE CONSTRAINT `constraint_unique_Household_id` FOR (n:`Household`) REQUIRE (n.`id`) IS UNIQUE;
CREATE CONSTRAINT `constraint_unique_Location_id` FOR (n:`Location`) REQUIRE (n.`id`) IS UNIQUE;
CREATE CONSTRAINT `constraint_unique_Person_id` FOR (n:`Person`) REQUIRE (n.`id`) IS UNIQUE;
CREATE CONSTRAINT `constraint_unique_Plan_id` FOR (n:`Plan`) REQUIRE (n.`id`) IS UNIQUE;
CREATE CONSTRAINT `constraint_unique_Run_id` FOR (n:`Run`) REQUIRE (n.`id`) IS UNIQUE;
