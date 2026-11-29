from fastapi.testclient import TestClient

from flowforge.api import create_app
from flowforge.errors import ValidationResponse


def test_openapi_validation_response_matches_the_wire():
    app = create_app()
    path = "/api/v1/workflows/{workflow_id}/versions"
    schema = app.openapi()
    reference = schema["paths"][path]["post"]["responses"]["422"]["content"][
        "application/json"
    ]["schema"]["$ref"]
    assert reference == "#/components/schemas/ValidationResponse"
    published = schema["components"]["schemas"]["ValidationResponse"]
    with_response = TestClient(app).post(
        path.format(workflow_id="dc8a140c-2cbf-45db-a028-ed59fa428b84"),
        content="{", headers={"Content-Type": "application/json"},
    )
    assert with_response.status_code == 422
    payload = with_response.json()
    assert set(payload) == set(published["required"])
    assert ValidationResponse.model_validate(payload).code == "VALIDATION_ERROR"
