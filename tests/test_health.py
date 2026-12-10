from httpx import ASGITransport, AsyncClient

from kutimo.main import app


async def test_health() -> None:
    # Given
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        # When
        response = await client.get("/health")

    # Then
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
