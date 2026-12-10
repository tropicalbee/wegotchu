CREATE CONSTRAINT `constraint_unique_Constraint_id` FOR (n:`Constraint`) REQUIRE (n.`id`) IS UNIQUE;
CREATE CONSTRAINT `constraint_unique_Limit_id` FOR (n:`Limit`) REQUIRE (n.`id`) IS UNIQUE;
CREATE CONSTRAINT `constraint_unique_Preference_id` FOR (n:`Preference`) REQUIRE (n.`id`) IS UNIQUE;
