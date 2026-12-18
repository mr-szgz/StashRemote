"""Check all operations against a Stash schema using read-only requests."""

import json
import sys
from urllib.request import Request, urlopen

from graphql import build_client_schema, get_introspection_query, parse, validate

from stashremote import api


def execute(query):
    request = Request(
        sys.argv[1].rstrip("/") + "/graphql",
        json.dumps({"query": query}).encode(),
        {"Content-Type": "application/json"},
    )
    with urlopen(request) as response:
        return json.load(response)["data"]


schema = build_client_schema(execute(get_introspection_query()))
for operation in [
    api.QUEUE,
    api.PERFORMERS,
    api.UNTAGGED_SCENES,
    api.ADD_PERFORMER,
    api.LOGS,
    api.SCAN,
    api.CLEAN,
    api.CLEAN_GENERATED,
    api.LIBRARIES,
    api.SCAN_SETTINGS,
    api.DIRECTORY,
    *api.TASKS.values(),
    api.STOP,
    api.cancel_jobs(["1", "2"])[0],
    api.CONFIGURE,
    api.CONFIGURE_SCAN,
    api.SETTINGS,
    api.PLUGINS,
    api.SET_PLUGIN,
    api.RELOAD_PLUGINS,
    api.RUN_PLUGIN,
]:
    assert not validate(schema, parse(operation)), validate(schema, parse(operation))
print("Jobs", len(execute(api.QUEUE)["jobQueue"]))
logs = execute(api.LOGS)["logs"]
print("Log entries", len(logs))
if logs:
    print(logs[0]["time"], logs[-1]["time"])
