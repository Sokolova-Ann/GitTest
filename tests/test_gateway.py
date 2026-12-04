from fastapi.testclient import TestClient
from gateway.main import app


def test_unknown_service():
    response = TestClient(app).get('/unknown/films')
    assert response.status_code == 404
    assert response.json()['error'] == 'Service not found'


def test_swagger_page():
    response = TestClient(app).get('/docs')
    assert response.status_code == 200
    assert '/unified-openapi.json' in response.text
