import json

from PySide6.QtCore import QUrl
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest

QUEUE = """
query Monitor {
  jobQueue { id description status progress subTasks addTime startTime endTime error }
}
"""
LOGS = "query Activity { logs { time level message } }"
SCAN = "mutation Scan($input: ScanMetadataInput!) { metadataScan(input: $input) }"
CLEAN = "mutation Clean($input: CleanMetadataInput!) { metadataClean(input: $input) }"
CLEAN_GENERATED = """
mutation CleanGenerated($input: CleanGeneratedInput!) {
  metadataCleanGenerated(input: $input)
}
"""
LIBRARIES = "query Libraries { configuration { general { stashes { path } } } }"
PERFORMERS = """
query Performers($q: String!, $page: Int!, $sort: String, $direction: SortDirectionEnum) {
  findPerformers(filter: {
    q: $q, page: $page, per_page: 40, sort: $sort, direction: $direction
  }) {
    count
    performers { id name disambiguation alias_list image_path tags { id name } }
  }
}
"""
RECENT_PERFORMERS = """
query RecentPerformers($ids: [ID!]!, $counts: Boolean!) {
  findPerformers(ids: $ids, filter: {per_page: -1}) {
    performers {
      id created_at updated_at
      scene_count @include(if: $counts)
      image_count @include(if: $counts)
    }
  }
}
"""
EDIT_PERFORMER = """
query EditPerformer($id: ID!) {
  findPerformer(id: $id) { id name alias_list tags { id } }
  findTags(filter: {per_page: -1, sort: "name"}) { tags { id name } }
}
"""
UPDATE_PERFORMER = """
mutation UpdatePerformer($input: PerformerUpdateInput!) {
  performerUpdate(input: $input) {
    id name disambiguation alias_list image_path tags { id name }
  }
}
"""
PERFORMER_IMAGE = """
query PerformerImage($id: ID!) { findPerformer(id: $id) { image_path } }
"""
PERFORMER_NAME = """
query PerformerName($name: String!) {
  findPerformers(performer_filter: {name: {modifier: EQUALS, value: $name}}) {
    count
  }
}
"""
CREATE_PERFORMER = """
mutation CreatePerformer($input: PerformerCreateInput!) {
  performerCreate(input: $input) { id name disambiguation alias_list image_path }
}
"""
UNTAGGED_SCENES = """
query UntaggedScenes($q: String!, $performer: ID!, $page: Int!) {
  findScenes(
    filter: {q: $q, page: $page, per_page: 250, sort: "id", direction: ASC}
    scene_filter: {performers: {modifier: EXCLUDES, value: [$performer]}}
  ) {
    count
    scenes {
      id
      created_at
      files { path }
      tags { name }
      performers { id name disambiguation alias_list }
    }
  }
}
"""
ADD_PERFORMER = """
mutation AddPerformer($ids: [ID!]!, $performer: ID!) {
  bulkSceneUpdate(input: {
    ids: $ids, performer_ids: {mode: ADD, ids: [$performer]}
  }) { id }
}
"""
SCAN_SETTINGS = """
query ScanSettings {
  configuration {
    general { stashes { path } }
    defaults {
      scan {
        rescan scanGenerateCovers scanGeneratePreviews scanGenerateImagePreviews
        scanGenerateSprites scanGeneratePhashes scanGenerateImagePhashes
        scanGenerateThumbnails scanGenerateClipPreviews
      }
    }
  }
}
"""
DIRECTORY = "query Folders($path: String!) { directory(path: $path) { directories } }"
FILE_DETAILS = """
query FileDetails($path: String!) {
  findFiles(
    file_filter: {path: {modifier: EQUALS, value: $path}}
    filter: {per_page: 1}
  ) { files { id size mod_time created_at updated_at } }
}
"""
FOLDER_TIMES = """
query FolderTimes($since: String!) {
  findFolders(
    folder_filter: {mod_time: {modifier: GREATER_THAN, value: $since}}
    filter: {per_page: -1}
  ) { folders { path mod_time } }
}
"""


def folder_details(paths):
    variables = {f"path{i}": path for i, path in enumerate(paths)}
    arguments = ", ".join(f"${key}: String!" for key in variables)
    fields = []
    for i, key in enumerate(variables):
        criterion = f"{{value: ${key}, modifier: EQUALS}}"
        fields.append(
            f"folder{i}: findFolders(folder_filter: {{path: {criterion}}}, "
            "filter: {per_page: 1}) { folders { sub_folders { id } } }"
        )
        fields.append(
            f"modified{i}: findFolders(folder_filter: {{path: {criterion}, "
            'mod_time: {modifier: GREATER_THAN, value: "0001-01-01T00:00:00Z"}}, '
            "filter: {per_page: 1}) { folders { mod_time } }"
        )
        fields.append(
            f"files{i}: findFiles(file_filter: {{dir: {criterion}}}) {{ count }}"
        )
    return f"query FolderDetails({arguments}) {{ {' '.join(fields)} }}", variables


TASKS = {
    "Generate previews": "mutation Previews { metadataGenerate(input: {previews: true}) }",
    "Generate sprites": "mutation Sprites { metadataGenerate(input: {sprites: true}) }",
    "Generate covers": "mutation Covers { metadataGenerate(input: {covers: true}) }",
    "Optimize database": "mutation Optimize { optimiseDatabase }",
}
STOP = "mutation Stop($id: ID!) { stopJob(job_id: $id) }"


def cancel_jobs(ids):
    if len(ids) == 1:
        return STOP, {"id": ids[0]}
    variables = {f"id{i}": uid for i, uid in enumerate(ids)}
    arguments = ", ".join(f"${name}: ID!" for name in variables)
    fields = " ".join(f"{name}: stopJob(job_id: ${name})" for name in variables)
    return f"mutation StopSelected({arguments}) {{ {fields} }}", variables


SETTINGS = """
query Settings {
  configuration {
    general {
      parallelTasks calculateMD5 previewAudio previewSegments previewSegmentDuration
      transcodeHardwareAcceleration writeImageThumbnails
    }
    defaults {
      scan {
        rescan scanGenerateCovers scanGeneratePreviews scanGenerateImagePreviews
        scanGenerateSprites scanGeneratePhashes scanGenerateImagePhashes
        scanGenerateThumbnails scanGenerateClipPreviews
      }
    }
  }
}
"""
CONFIGURE = """
mutation Configure($general: ConfigGeneralInput!) {
  configureGeneral(input: $general) { parallelTasks }
}
"""
CONFIGURE_SCAN = """
mutation ConfigureScan($scan: ScanMetadataInput!) {
  configureDefaults(input: {scan: $scan}) { scan { rescan } }
}
"""
PLUGINS = """
query Plugins { plugins { id name version enabled description tasks { name } } }
"""
SET_PLUGIN = """
mutation SetPlugin($enabled: BoolMap!) { setPluginsEnabled(enabledMap: $enabled) }
"""
RELOAD_PLUGINS = "mutation ReloadPlugins { reloadPlugins }"
RUN_PLUGIN = """
mutation RunPlugin($id: ID!, $task: String!) {
  runPluginTask(plugin_id: $id, task_name: $task)
}
"""


class Stash:
    def __init__(self, parent):
        self.network = QNetworkAccessManager(parent)
        self.network.setAutoDeleteReplies(True)

    def portrait(self, url, key, path, receive):
        base = QUrl(url)
        target = base.resolved(QUrl(path))
        request = QNetworkRequest(target)
        if key and (base.scheme(), base.authority()) == (
            target.scheme(),
            target.authority(),
        ):
            request.setRawHeader(b"ApiKey", key.encode())
        reply = self.network.get(request)
        reply.finished.connect(lambda: receive(reply.readAll()))

    def send(self, url, key, query, variables, receive):
        request = QNetworkRequest(QUrl(url.rstrip("/") + "/graphql"))
        if query == QUEUE:
            request.setTransferTimeout(30_000)
        request.setRawHeader(b"Content-Type", b"application/json")
        if key:
            request.setRawHeader(b"ApiKey", key.encode())
        body = json.dumps({"query": query, "variables": variables}).encode()
        reply = self.network.post(request, body)
        reply.finished.connect(
            lambda: receive(json.loads(bytes(reply.readAll()))["data"])
        )
        return reply
