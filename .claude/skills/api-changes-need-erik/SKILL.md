---
name: api-changes-need-erik
description: In this project the API (the api/ folder) is never changed to fit the web GUI, and any change to it needs Erik's explicit instruction first. Use whenever working on the web app or frontend, whenever a task seems to need a new, different or removed API route, parameter, response field or status code, and before editing anything in api/ or the classes its routes return.
---

# The API is not changed to fit the web GUI

Erik asked for this on 2026-12-14: never change the API to fit the web GUI. Changing
the API is a careful thing that requires his instructions.

The API is the contract that the web app is built against. The web app adapts to the
API, never the other way round.

## What counts as changing the API

Anything a caller of the API could notice:

- adding, removing or renaming a route, or changing its method or path
- adding, removing, renaming or retyping a path, query or body parameter
- changing what a route returns: its fields, their names, types or meaning
- changing a status code, or when it is returned
- changing what a route does, such as what it writes or when it commits

This includes changes made indirectly. The routes return classes that live outside
`api/`, such as `PlanSummary`, `PlannedChange`, `PreviewClusterResult`, `ClusterSettings`, `Platform`,
`ReconcileClusterResult`, `Result`, `ReconcileClusterRoleResult`, `ReconcileCatalogResult`, `DropRoleResult`, `OrphanedRole` and `PlanWarning`. Editing a field of one of them
changes the API.

## What to do

When working on the web GUI and the API does not offer what the GUI needs, or offers
it in an awkward shape:

1. Do not edit `api/` or the classes its routes return.
2. Make the GUI work with the API as it is, when that is possible: combine calls,
   reshape the data in the frontend, or leave the feature out.
3. Tell Erik what is missing: which screen or action needs it, what the API offers
   today, and what change would solve it. Then wait for his instruction.

When Erik instructs a change to the API:

1. Do exactly the change he asked for, and no other change to the API with it.
2. If the instruction leaves a choice open that a caller would notice, such as a
   field name or a status code, ask him before choosing.
3. Update `docs/api.md` in the same change.
4. Say in the report which routes or fields changed, so that the web app can follow.

An instruction to change the API covers that change only. It does not carry over to
the next task.

## What does not need his instruction

- Reading the API's code, and calling the API from the web app.
- Changes that no caller can notice, such as renaming a private function, when they
  are part of a task Erik gave. If in doubt whether a caller could notice, treat it
  as a change to the API.
