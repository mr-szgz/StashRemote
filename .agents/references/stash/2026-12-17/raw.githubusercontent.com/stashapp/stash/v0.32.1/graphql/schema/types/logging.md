<!--
source: https://raw.githubusercontent.com/stashapp/stash/v0.32.1/graphql/schema/types/logging.graphql
retrieved: 2026-12-17T22:26:06.150246+00:00
final_url: https://raw.githubusercontent.com/stashapp/stash/v0.32.1/graphql/schema/types/logging.graphql
content_type: text/plain
-->

enum LogLevel {
  Trace
  Debug
  Info
  Progress
  Warning
  Error
}

type LogEntry {
  time: Time!
  level: LogLevel!
  message: String!
}
