# Stash GraphQL v0.32.1

Captured 2026-12-17. [Source inventory](SOURCE_URLS.md)

## Upstream contract

The [root schema](raw.githubusercontent.com/stashapp/stash/v0.32.1/graphql/schema/schema.md) defines jobQueue, logs, configuration and job mutations. The [job type](raw.githubusercontent.com/stashapp/stash/v0.32.1/graphql/schema/types/job.md) uses an ID and a status. Progress and subTasks are nullable. Use stopJob(job_id: ID!) for one job.

[Scan and generation inputs](raw.githubusercontent.com/stashapp/stash/v0.32.1/graphql/schema/types/metadata.md) support paths and individual generation flags. Scan, generation and optimiseDatabase return job IDs. [General configuration](raw.githubusercontent.com/stashapp/stash/v0.32.1/graphql/schema/types/config.md) accepts parallelTasks for scan and generation. [Log entries](raw.githubusercontent.com/stashapp/stash/v0.32.1/graphql/schema/types/logging.md) contain time, level and message.

## Observed locally

The server reported v0.32.1, build 297623e8a. POST /graphql worked without a key. The application loaded jobs, parallelTasks and newest-first log entries. All operations validated against introspection. Mutations were tested on a local HTTP fixture only. Other server versions have not been verified.

PippyPlayer's StashApiVideoProvider.kt supplies the ApiKey request header only when configured. StashRemote uses that convention.
