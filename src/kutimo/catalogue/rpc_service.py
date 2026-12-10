from uuid import UUID, uuid4

from grpc import StatusCode
from grpc.aio import ServicerContext
from sqlalchemy.exc import IntegrityError

from kutimo.catalogue.categories import Category, CategoryRepository
from kutimo.rpc.context import PermissionCheck, RpcContext
from kutimo.rpc.errors import RpcFailure
from kutimo.rpc.pagination import decode_page_token, encode_page_token, page_size
from kutimo.rpc.resource_names import resource_id
from kutimo.rpc.v1 import category_pb2 as pb
from kutimo.rpc.v1.category_pb2_grpc import CategoryServiceServicer


class CategoryService(CategoryServiceServicer):
    def __init__(self, context: RpcContext, permission: str | None) -> None:
        self._context = context
        self._permission = PermissionCheck(
            permission,
            "CATEGORY_PERMISSION_DENIED",
            "The caller cannot manage categories.",
        )

    async def ListCategories(
        self,
        request: pb.ListCategoriesRequest,
        context: ServicerContext[pb.ListCategoriesRequest, pb.ListCategoriesResponse],
    ) -> pb.ListCategoriesResponse:
        async with self._context.request(context) as (connection, _):
            limit = page_size(request.page_size)
            after = (
                UUID(bytes=decode_page_token(request.page_token, b"C", 16))
                if request.page_token
                else None
            )
            categories = await CategoryRepository(connection).list(
                limit=limit + 1, after=after
            )
            result = pb.ListCategoriesResponse()
            for category in categories[:limit]:
                _write_category(result.categories.add(), category)
            if len(categories) > limit:
                result.next_page_token = encode_page_token(
                    b"C" + categories[limit - 1].id.bytes
                )
            return result

    async def GetCategory(
        self,
        request: pb.GetCategoryRequest,
        context: ServicerContext[pb.GetCategoryRequest, pb.Category],
    ) -> pb.Category:
        async with self._context.request(context) as (connection, _):
            category_id = resource_id(request.name, "categories")
            category = await CategoryRepository(connection).get(category_id)
            if category is None:
                raise _category_missing()
            return _category_message(category)

    async def CreateCategory(
        self,
        request: pb.CreateCategoryRequest,
        context: ServicerContext[pb.CreateCategoryRequest, pb.Category],
    ) -> pb.Category:
        async with self._context.request(context, permission=self._permission) as (
            connection,
            _,
        ):
            category_id = UUID(request.category_id) if request.category_id else uuid4()
            category = Category(
                category_id,
                _display_name(request.category.display_name),
                request.category.description,
            )
            try:
                await CategoryRepository(connection).add(category)
            except IntegrityError:
                raise RpcFailure(
                    StatusCode.ALREADY_EXISTS,
                    "CATEGORY_ALREADY_EXISTS",
                    "A category with that ID already exists.",
                ) from None
            return _category_message(category)

    async def UpdateCategory(
        self,
        request: pb.UpdateCategoryRequest,
        context: ServicerContext[pb.UpdateCategoryRequest, pb.Category],
    ) -> pb.Category:
        async with self._context.request(context, permission=self._permission) as (
            connection,
            _,
        ):
            patch = request.category
            category_id = resource_id(patch.name, "categories")
            repository = CategoryRepository(connection)
            current = await repository.get(category_id, for_update=True)
            if current is None:
                raise _category_missing()
            editable = {"display_name", "description"}
            mask = set(request.update_mask.paths)
            if mask == {"*"}:
                mask = editable
            elif not mask:
                mask = {field.name for field, _value in patch.ListFields()} & editable
            else:
                mask -= {"name"}
            if mask - editable:
                raise ValueError("The field mask contains an unsupported path.")
            if not mask:
                return _category_message(current)
            category = Category(
                category_id,
                _display_name(patch.display_name)
                if "display_name" in mask
                else current.display_name,
                patch.description if "description" in mask else current.description,
            )
            if not await repository.update(category):
                raise _category_missing()
            return _category_message(category)


def _write_category(message: pb.Category, category: Category) -> None:
    message.name = f"categories/{category.id}"
    message.display_name = category.display_name
    message.description = category.description


def _category_message(category: Category) -> pb.Category:
    message = pb.Category()
    _write_category(message, category)
    return message


def _display_name(name: str) -> str:
    if not name.strip():
        raise ValueError("A category display name is required.")
    return name


def _category_missing() -> RpcFailure:
    return RpcFailure(StatusCode.NOT_FOUND, "CATEGORY_NOT_FOUND", "Category not found.")
