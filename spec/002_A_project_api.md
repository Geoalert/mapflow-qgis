# 002_A Project API

## Purpose
Define the REST API contracts for project management consumed by this plugin.

## Endpoints

### `POST /projects`
Create a new project.

### `GET /projects/{id}`
Get project details. Response includes `billingType`, `workflowDefs`, `shareProject`.

### `POST /projects/page`
List projects with pagination.

### `PUT /projects/{id}`
Update project name/settings.

### `DELETE /projects/{id}`
Delete a project and its resources.

## Plugin behaviour

- **Rename** (name and description) and **delete** are offered to the project's owner, and never for the
  default project. Delete asks for confirmation first: it removes the project's processings with it.
- **Sharing** stays in Mapflow Web: the plugin's "Share" opens the project there.
- The list is paged (`POST /projects/page`), **newest first** (`sortBy: CREATED`, `sortOrder: DESC`), with the
  name search applied on the server (`filter`). A Sort button offers Newest first, Oldest first, Recently
  updated and Name A–Z; each is a `sortBy` / `sortOrder` of the request, never a sort of the tiles already
  loaded, so a new order asks for the first page again, with the search that is on. The pinned projects are all
  held by the plugin and take the same order locally. The order holds while QGIS runs and is not stored
  (`003_local_storage.md`): QGIS starts with newest first. The session's own project list is newest first too.
- A tile shows the date the list runs by: "Created …", or "Updated …" in the Recently updated order.
