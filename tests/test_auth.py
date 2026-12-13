"""Auth semantics for the OpenAI-compatible surface (``/v1/*``)."""

import pytest
from conftest import ACCESS_TOKEN, AUTH_HEADERS


def _client(module):
    return module.app.test_client()


def test_models_without_authorization_returns_401(load_app):
    module = load_app()
    response = _client(module).get("/v1/models")

    assert response.status_code == 401
    body = response.get_json()
    assert body["error"]["type"] == "invalid_request_error"
    assert "Authorization" in body["error"]["message"]


def test_models_with_wrong_token_returns_401(load_app):
    module = load_app()
    response = _client(module).get(
        "/v1/models", headers={"Authorization": "Bearer wrong-token"}
    )

    assert response.status_code == 401
    assert response.get_json()["error"]["message"] == "Incorrect API key provided."


def test_models_with_non_bearer_scheme_returns_401(load_app):
    module = load_app()
    response = _client(module).get(
        "/v1/models", headers={"Authorization": f"Basic {ACCESS_TOKEN}"}
    )

    assert response.status_code == 401


def test_models_with_empty_token_returns_401(load_app):
    module = load_app()
    response = _client(module).get(
        "/v1/models", headers={"Authorization": "Bearer    "}
    )

    assert response.status_code == 401


def test_models_with_valid_token_returns_catalogue(load_app):
    module = load_app()
    response = _client(module).get("/v1/models", headers=AUTH_HEADERS)

    assert response.status_code == 200
    body = response.get_json()
    assert body["object"] == "list"
    assert [item["id"] for item in body["data"]] == list(module.SUPPORTED_MODELS)
    for item in body["data"]:
        assert item["object"] == "model"
        assert item["owned_by"] == "Qianxia666"


def test_missing_server_token_returns_503(load_app):
    module = load_app(API_ACCESS_TOKEN=None)
    response = _client(module).get("/v1/models", headers=AUTH_HEADERS)

    assert response.status_code == 503
    assert response.get_json()["error"]["type"] == "server_error"


def test_transcription_endpoint_requires_auth(load_app, fake_upstream):
    module = load_app()
    fake_upstream(module)
    response = _client(module).post(
        "/v1/audio/transcriptions",
        data={"model": module.MODEL_CALIBRATE},
        content_type="multipart/form-data",
    )

    assert response.status_code == 401


def test_ui_routes_are_not_behind_token_auth(load_app):
    module = load_app()
    assert _client(module).get("/healthz").status_code == 200


@pytest.mark.parametrize("path", ["/v1/does-not-exist", "/api/does-not-exist"])
def test_unknown_api_paths_return_json_404(load_app, path):
    module = load_app()
    response = _client(module).get(path, headers=AUTH_HEADERS)

    assert response.status_code == 404
    assert "error" in response.get_json()


def test_wrong_method_returns_json_405(load_app):
    module = load_app()
    response = _client(module).get(
        "/v1/audio/transcriptions", headers=AUTH_HEADERS
    )

    assert response.status_code == 405
    assert response.get_json()["error"]["type"] == "invalid_request_error"
