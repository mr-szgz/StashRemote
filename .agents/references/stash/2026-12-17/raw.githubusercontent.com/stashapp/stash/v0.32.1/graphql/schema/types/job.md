<!--
source: https://raw.githubusercontent.com/stashapp/stash/v0.32.1/graphql/schema/types/job.graphql
retrieved: 2026-12-17T22:24:51.628235+00:00
final_url: https://raw.githubusercontent.com/stashapp/stash/v0.32.1/graphql/schema/types/job.graphql
content_type: text/plain
-->

enum JobStatus {
  READY
  RUNNING
  FINISHED
  STOPPING
  CANCELLED
  FAILED
}

type Job {
  id: ID!
  status: JobStatus!
  subTasks: [String!]
  description: String!
  progress: Float
  startTime: Time
  endTime: Time
  addTime: Time!
  error: String
}

input FindJobInput {
  id: ID!
}

enum JobStatusUpdateType {
  ADD
  REMOVE
  UPDATE
}

type JobStatusUpdate {
  type: JobStatusUpdateType!
  job: Job!
}
