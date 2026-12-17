---
name: reuse-existing-types
description: In this project the types in shared/postgres/ are the only classes for PostgreSQL objects; no second class is made that copies their fields for the API, the store, an edit or a response. Use before adding any class, dataclass, pydantic model or type alias here, and whenever a route, a store function or a form needs to take, return or save a role, grant, schema, catalog or cluster.
---

# Use the types we already have

Erik asked for this on 2026-12-16, after the routes for roles had been given a
`RoleEdit` and a `DeclaredRole` that each repeated every field of `Role`: "you dont
need to extend like this. We already have the types".

Each PostgreSQL object has one class: `Role`, `Schema`, `Catalog`, `Cluster` (how to reach
it), `ClusterDeclaration` (what should be in it) and the
grants, all in `shared/postgres/`, except the two about clusters, which are in
`api/cluster.py`. The same `Role` is declared, read from the cluster, stored,
planned with, and taken and returned by the API.

## Do not

- make a variant of a type for one use, such as `RoleEdit`, `RoleResponse`, `RoleRow`
  or `DeclaredRole`
- subclass a type to add or hide a field
- make a file named after an object that already has one, such as `api/storing/roles.py`

## Instead

| Need | Do this |
| --- | --- |
| A route takes or returns the object | Use the class itself as the body and the return type. |
| A field must not be returned, such as a password hash | Leave it out at the route, with `response_model_exclude`. |
| A field may not be set by the caller | Refuse the request at the route when it is set. |
| A changed copy | `dataclasses.replace`. |
| Saving or loading the object | A method of `Store` in `api/storing/store.py` that takes or returns the class. |

## When a new class is right

When it is a concept that no existing class describes, such as `Plan`, `ReconcileClusterResult` or
`ClusterSettings`. Search `shared/`, `api/reconciling/` and `api/storing/` first. If most of the new
class's fields are already on an existing one, it is a copy and not a new concept.

If an existing type really cannot do the job, say why and ask Erik before adding one.
