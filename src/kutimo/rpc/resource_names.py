from uuid import UUID


def resource_id(name: str, collection: str) -> UUID:
    prefix, _, identifier = name.partition("/")
    if prefix != collection:
        raise ValueError(f"Use a resource name in the form {collection}/<UUID>.")
    return UUID(identifier)
