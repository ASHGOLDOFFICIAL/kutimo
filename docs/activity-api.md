# Activity gRPC API

The Protobuf contract is [activity.proto](../src/kutimo/rpc/v1/activity.proto).
In development, run `grpcurl -plaintext 127.0.0.1:8000 list` to discover the
services. Production clients should connect over TLS through a gRPC-capable
ingress and keep the plaintext backend on a private network.

All activity calls require `authorization: Bearer <access-token>` metadata.
Kutimo verifies the token against Autentigo's dedicated access public key and
takes the record owner from the verified subject. The standard health service
and reflection can be called without a token.

| RPC | Behavior |
|---|---|
| `ListActivityTemplates` | List published templates. Accepts an optional filter. |
| `GetActivityTemplate` | Get the published version and field definitions. |
| `CreateActivityRecord` | Log an activity against the supplied published template version. |
| `ListActivityRecords` | List the caller's active records, newest occurrence first. |
| `GetActivityRecord` | Get a record owned by the caller, including a retained deleted record. |
| `UpdateActivityRecord` | Edit the timestamp or values against the original template version. |
| `DeleteActivityRecord` | Mark an owned record deleted and return it with `delete_time`. |

## Template administration

`ActivityTemplateAdminService` lets administrators create templates and
replacement drafts, retrieve and edit drafts, publish a version, and archive a
published version. Set `RAJTIGO_BASE_URL` to the deployment's Rajtigo API base
URL ending in `/v1`, and set `RAJTIGO_ACTIVITY_TEMPLATES_PERMISSION` to the
provisioned permission identifier.

Each administration call checks the verified user and configured permission
through Rajtigo with the original bearer token. A denial returns
`PERMISSION_DENIED`, an invalid response returns `INTERNAL`, and an unavailable
service returns `UNAVAILABLE`. Published template discovery and activity
ownership checks require the bearer token.

## Resources and pagination

Resource names use `activityTemplates/{uuid}` and `activityRecords/{uuid}`.
Send an occurrence timestamp with up to microsecond precision. Earlier
occurrences are accepted. Field bounds are decimal strings to preserve
precision.

List requests take `page_size` and `page_token`. The default size is 50, capped
at 100. Send the returned token with the same caller and filter. An empty next
token means the last page has been reached. Template discovery accepts one
[AIP-160 filter](https://google.aip.dev/160), `category_id = "<UUID>"`.
An empty filter lists across categories. Unsupported expressions return
`INVALID_ARGUMENT`.

History excludes deleted activities by default. Use `show_deleted` to include
them. Keep that setting the same when using a page token. Deleted activities
are retained indefinitely and excluded from tracking.

Errors use canonical gRPC status codes and include a `google.rpc.Status` with
an `ErrorInfo` detail in `grpc-status-details-bin` trailers. For example,
requests for another user's records return `NOT_FOUND` with reason
`ACTIVITY_RECORD_NOT_FOUND`. [AIP-193](https://google.aip.dev/193)

## AIP deviations

- Kutimo records deletion time and retains deleted records indefinitely.
  Recovery and permanent purge RPCs are outside the current activity API.
- The client API uses native gRPC. The service definitions omit HTTP
  transcoding bindings.
- An activity references both the template name and the exact published version
  so a form submits against the schema it displayed.
