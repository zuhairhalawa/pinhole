CREATE CONSTRAINT `action_name` FOR (n:`Action`) REQUIRE (n.`name`) IS UNIQUE;
CREATE CONSTRAINT `job_id` FOR (n:`Job`) REQUIRE (n.`id`) IS UNIQUE;
CREATE CONSTRAINT `publisher_name` FOR (n:`Publisher`) REQUIRE (n.`name`) IS UNIQUE;
CREATE CONSTRAINT `repo_name` FOR (n:`Repo`) REQUIRE (n.`name`) IS UNIQUE;
CREATE CONSTRAINT `secret_id` FOR (n:`Secret`) REQUIRE (n.`id`) IS UNIQUE;
CREATE CONSTRAINT `version_id` FOR (n:`Version`) REQUIRE (n.`id`) IS UNIQUE;
CREATE CONSTRAINT `workflow_id` FOR (n:`Workflow`) REQUIRE (n.`id`) IS UNIQUE;
