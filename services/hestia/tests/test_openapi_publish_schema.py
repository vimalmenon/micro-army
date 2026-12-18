import main


def _publish_operation(schema):
    publish_paths = [
        path
        for path in schema["paths"]
        if path.endswith("/hub/knowledge/publish") or "publish" in path
    ]
    assert publish_paths
    path = publish_paths[0]
    return path, schema["paths"][path]["post"]


def test_openapi_schema_generates_and_includes_publish_endpoint():
    schema = main.app.openapi()

    assert schema["openapi"].startswith("3.")
    path, operation = _publish_operation(schema)
    assert path == "/api/v1/hub/knowledge/publish"
    assert operation["summary"] == "Publish a hub knowledge item"


def test_publish_operation_references_request_and_response_models():
    schema = main.app.openapi()
    _, operation = _publish_operation(schema)

    request_ref = operation["requestBody"]["content"]["application/json"]["schema"][
        "$ref"
    ]
    response_ref = operation["responses"]["200"]["content"]["application/json"][
        "schema"
    ]["$ref"]
    assert request_ref.endswith("/HubKnowledgePublishRequest")
    assert response_ref.endswith("/HubKnowledgePublishResponse")
    assert "HubKnowledgePublishRequest" in schema["components"]["schemas"]
    assert "HubKnowledgePublishResponse" in schema["components"]["schemas"]


def test_publish_operation_uses_cognito_oauth2_security_scheme():
    schema = main.app.openapi()
    _, operation = _publish_operation(schema)

    assert {"CognitoOAuth2": []} in operation["security"]
    scheme = schema["components"]["securitySchemes"]["CognitoOAuth2"]
    assert scheme["type"] == "oauth2"
    flow = scheme["flows"]["authorizationCode"]
    assert "amazoncognito.com" in flow["authorizationUrl"]
    assert "amazoncognito.com" in flow["tokenUrl"]
    assert "openid" in flow["scopes"]


def test_custom_openapi_caches_schema():
    main.app.openapi_schema = None
    first = main.app.openapi()
    second = main.app.openapi()
    assert first is second
