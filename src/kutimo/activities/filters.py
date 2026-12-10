import re
from uuid import UUID

_category_equality = re.compile(r'category_id\s*=\s*"([0-9a-fA-F-]{36})"')


class InvalidActivityTemplateFilter(ValueError):
    pass


def category_filter(expression: str | None) -> UUID | None:
    if expression is None or not expression.strip():
        return None
    match = _category_equality.fullmatch(expression.strip())
    if match is not None:
        try:
            return UUID(match[1])
        except ValueError:
            pass
    raise InvalidActivityTemplateFilter(
        'Use a category filter in the form category_id = "<UUID>".'
    )
