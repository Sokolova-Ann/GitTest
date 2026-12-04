import pytest

pytestmark = pytest.mark.integration


def test_catalog_crud(api, admin, make_film):
    code, data = make_film()
    assert api.get(f'/catalog/films/{code}').json()['title'] == data['title']
    result = api.get('/catalog/films', params={'q':data['title'], 'genre':'Drama'})
    assert result.status_code == 200
    assert any(f['code'] == code for f in result.json())
    data['rating'] = 9
    assert api.put(f'/catalog/admin/films/{code}', json=data, headers=admin).status_code == 200
    assert api.get(f'/catalog/films/{code}').json()['rating'] == 9
    assert api.delete(f'/catalog/admin/films/{code}', headers=admin).status_code == 200
    assert api.get(f'/catalog/films/{code}').status_code == 404


@pytest.mark.parametrize('field,value', [('title',''),('rating',11),('duration_sec',0)])
def test_invalid_film(api, admin, field, value):
    data = {'title':'Invalid test','genre':'Drama','duration_sec':120,'rating':8}
    data[field] = value
    assert api.post('/catalog/films', json=data, headers=admin).status_code == 422


def test_admin_required(api):
    assert api.get('/catalog/admin/users').status_code == 403


def test_registration_login(api, make_user):
    name = make_user()
    data = {'username':name,'password':'TestPass123'}
    assert api.post('/catalog/users/login', json=data).status_code == 200
    assert api.post('/catalog/users/register', json=data).status_code == 400
    data['password'] = 'wrong'
    assert api.post('/catalog/users/login', json=data).status_code == 401


def test_checkout(api, make_user):
    name = make_user()
    path = f'/catalog/users/{name}'
    assert api.post(path+'/checkout', json={'plan':'monthly','promo':'INVALID'}).status_code == 422
    assert api.post(path+'/checkout', json={'plan':'monthly','success':False}).status_code == 402
    assert api.get(path+'/subscription').json()['is_active'] is False
    assert api.post(path+'/checkout', json={'plan':'monthly','promo':'DEMO10'}).status_code == 200
    assert api.get(path+'/subscription').json()['is_active'] is True
    assert api.delete(path+'/subscription').status_code == 200
    assert api.get(path+'/subscription').json()['is_active'] is False


def test_room_requires_subscription(api, make_user):
    assert api.post('/rooms/rooms', params={'owner_username':make_user()}).status_code == 403


def test_room_join_close(api, room, make_user):
    code, owner = room
    member = make_user()
    path = f'/rooms/rooms/{code}'
    assert api.post(path+'/join', params={'username':member}).json()['role'] == 'member'
    assert api.post(path+'/strict', params={'username':member,'enabled':True}).status_code == 403
    assert api.post(path+'/strict', params={'username':owner,'enabled':True}).status_code == 200
    assert api.post(path+'/close', params={'username':owner}).status_code == 200
    assert api.post(path+'/join', params={'username':member}).status_code == 409


def test_chat_reaction(api, room):
    code, owner = room
    path = f'/rooms/rooms/{code}'
    assert api.post(path+'/chat', json={'username':owner,'message':'   '}).status_code == 422
    response = api.post(path+'/chat', json={'username':owner,'message':'Test message','position_sec':12})
    assert response.status_code == 200, response.text
    assert response.json()['position_sec'] == 12
    response = api.post(path+'/reactions', json={'username':owner,'emoji':'👍','position_sec':12})
    assert response.status_code == 200, response.text
    assert response.json()['position_sec'] == 12
    assert api.post(path+'/reactions', json={'username':owner,'emoji':'👍','position_sec':-1}).status_code == 422


def test_poll(api, room, make_film):
    code, owner = room
    first, _ = make_film()
    second, _ = make_film()
    path = f'/rooms/rooms/{code}/poll'
    assert api.post(path, params={'username':owner}, json=[first]).status_code == 422
    response = api.post(path, params={'username':owner}, json=[first,second])
    assert response.status_code == 200, response.text
    vote = f'/rooms/by-code/{code}/poll/vote/{first}'
    assert api.post(vote, params={'username':owner}).status_code == 200
    assert api.post(vote, params={'username':owner}).status_code == 409
    assert api.post(f'/rooms/by-code/{code}/poll/finish', params={'username':owner}).status_code == 200
