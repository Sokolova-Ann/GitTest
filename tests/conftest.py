import os
import uuid
import pytest
import httpx


def pytest_addoption(parser):
    parser.addoption('--integration', action='store_true', help='Run tests against Docker API')


def pytest_collection_modifyitems(config, items):
    if not config.getoption('--integration'):
        for item in items:
            if 'integration' in item.keywords:
                item.add_marker(pytest.mark.skip(reason='Use --integration to run against Docker'))


@pytest.fixture(scope='session')
def api():
    with httpx.Client(base_url=os.getenv('TEST_API_URL', 'http://127.0.0.1:8000'), timeout=20) as client:
        try:
            response = client.get('/unified-openapi.json')
            response.raise_for_status()
        except httpx.HTTPError as exc:
            pytest.fail(f'Start Docker Compose first: {exc}')
        yield client


@pytest.fixture
def admin():
    return {'X-Admin-Token': os.getenv('TEST_ADMIN_TOKEN', 'admin')}


@pytest.fixture
def make_user(api, admin):
    names = []
    def create():
        name = 'pt_' + uuid.uuid4().hex[:16]
        response = api.post('/catalog/users/register', json={'username': name, 'password': 'TestPass123'})
        assert response.status_code == 200, response.text
        names.append(name)
        return name
    yield create
    for name in names:
        response = api.delete(f'/catalog/admin/users/{name}', headers=admin)
        assert response.status_code in (200, 404), response.text


@pytest.fixture
def make_film(api, admin):
    codes = []
    def create():
        data = {'title': 'Pytest ' + uuid.uuid4().hex, 'genre': 'Drama', 'duration_sec': 120, 'rating': 8.0}
        response = api.post('/catalog/films', json=data, headers=admin)
        assert response.status_code == 200, response.text
        code = response.json()['code']
        codes.append(code)
        return code, data
    yield create
    for code in codes:
        response = api.delete(f'/catalog/admin/films/{code}', headers=admin)
        assert response.status_code in (200, 404), response.text


@pytest.fixture
def room(api, admin, make_user):
    owner = make_user()
    assert api.post(f'/catalog/users/{owner}/checkout', json={'plan':'monthly'}).status_code == 200
    response = api.post('/rooms/rooms', params={'owner_username':owner})
    assert response.status_code == 200, response.text
    code = response.json()['room_code']
    yield code, owner
    response = api.delete(f'/rooms/admin/rooms/{code}', headers=admin)
    assert response.status_code in (200, 404), response.text
