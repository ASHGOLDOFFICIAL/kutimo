# Category gRPC API

The [category contract](../src/kutimo/rpc/v1/category.proto) exposes
`aulune.kutimo.v1.CategoryService`. Resource names use `categories/{uuid}`.

| RPC | Behavior |
|---|---|
| `ListCategories` | List categories in UUID order. Use `page_size` and `page_token` to paginate. |
| `GetCategory` | Get one category by resource name. |
| `CreateCategory` | Create a category with a display name and optional description. Supply `category_id` to choose its UUID. |
| `UpdateCategory` | Edit the display name or description using `update_mask` or field presence. |

All calls require an Autentigo access token. Create and update also forward
that token to Rajtigo and check `RAJTIGO_CATEGORIES_PERMISSION` at the configured
`RAJTIGO_BASE_URL`. Configure the provisioned category permission independently
of the activity template permission.

List defaults to 50 results and caps the page size at 100. An empty
`next_page_token` signals the last page. Errors use
[AIP-193](https://google.aip.dev/193) with gRPC status details.
