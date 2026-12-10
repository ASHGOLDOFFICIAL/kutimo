import re
from uuid import UUID


def resource_id(name: str, collection: str) -> UUID:
    prefix, _, identifier = name.partition("/")
    if prefix != collection:
        raise ValueError(f"Use a resource name in the form {collection}/<UUID>.")
    return UUID(identifier)


def version_id(name: str, collection: str) -> tuple[UUID, int]:
    template, separator, raw_version = name.partition("/versions/")
    if not separator or not re.fullmatch(r"[1-9][0-9]{0,9}", raw_version):
        raise ValueError(
            f"Use a resource name in the form {collection}/<UUID>/versions/<version>."
        )
    version = int(raw_version)
    if version >= 2**31:
        raise ValueError("The template version exceeds the supported range.")
    return resource_id(template, collection), version
