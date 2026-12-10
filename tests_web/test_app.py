from concurrent.futures import ThreadPoolExecutor
import sqlite3

import pytest
from fastapi.testclient import TestClient

import web.app as module
from web.app import create_app
from web.counting import count, count_choices


@pytest.fixture
def clients(tmp_path):
    app = create_app(tmp_path / 'test.sqlite', secure_cookies=False)
    with TestClient(app) as owner, TestClient(app) as voter:
        yield owner, voter, app, tmp_path / 'test.sqlite'


def session(owner):
    link = owner.post('/api/sessions', json={}).json()['owner_path']
    path, secret = link.split('#')
    base = path.removesuffix('/owner')
    assert owner.post(base + '/api/auth', json={'secret': secret}).status_code == 200
    return base, secret


def publish(owner, base):
    assert owner.put(base + '/api/options', json={'title': 'Lunch?', 'options': ['A', 'B', 'C']}).status_code == 200
    assert owner.post(base + '/api/publish', json={}).status_code == 200


def test_complete_flow_privacy_and_branding(clients):
    owner, voter, app, path = clients
    base, secret = session(owner)
    assert voter.get(base + '/vote').status_code == 404
    assert voter.get(base + '/api/results').status_code == 403
    assert voter.post(base + '/api/close', json={}).status_code == 403
    assert owner.post(base + '/api/publish', json={}).status_code == 422
    publish(owner, base)
    assert owner.get(base + '/api/results').json()['winner'] == -1
    for page in ['/', base + '/owner', base + '/vote', '/missing']:
        response = voter.get(page)
        assert 'built with cjr-' in response.text
        assert '/static/cjr-minus-logo.jpg' in response.text
    assert voter.post(base + '/api/ballots', json={'ranking': [2, 1]}).status_code == 200
    assert voter.post(base + '/api/ballots', json={'ranking': [0]}).status_code == 200
    assert owner.get(base + '/api/results').json()['ballot_count'] == 1
    assert owner.get(base + '/api/results').json()['winner'] == 2
    assert set(voter.get(base + '/api/options').json()) == {'title', 'options', 'status', 'submitted', 'selection_count'}
    assert 'Your vote' in voter.get(base + '/vote').text
    assert secret not in voter.get(base + '/vote').text
    assert owner.put(base + '/api/options', json={'title':'Changed', 'options':['X','Y']}).status_code == 409
    assert owner.post(base + '/api/close', json={}).status_code == 200
    assert owner.post(base + '/api/close', json={}).status_code == 200
    assert 'is made.' in voter.get(base + '/vote').text
    with TestClient(app) as fresh:
        assert fresh.get(base + '/vote').status_code == 200
        assert fresh.post(base + '/api/ballots', json={'ranking':[0]}).status_code in (403, 409)
    # Reopen app against the same volume and authenticate with the original link.
    with TestClient(create_app(path, secure_cookies=False)) as reopened:
        assert reopened.post(base + '/api/auth', json={'secret':secret}).status_code == 200
        result = reopened.get(base + '/api/results').json()
        assert result['status'] == 'closed' and result['ballot_count'] == 1 and result['winner'] == 2


@pytest.mark.parametrize('ranking', [[0,0], [-1], [3], [True], ['1']])
def test_invalid_ballots(clients, ranking):
    owner, voter, _, _ = clients
    base, _ = session(owner)
    publish(owner, base)
    voter.get(base + '/vote')
    assert voter.post(base + '/api/ballots', json={'ranking': ranking}).status_code == 422
    assert owner.get(base + '/api/results').json()['ballot_count'] == 0


def test_validation_and_auth(clients):
    owner, voter, _, _ = clients
    base, _ = session(owner)
    for options in [['A',' a '], ['', 'B'], ['A'], ['A' * 121, 'B']]:
        assert owner.put(base + '/api/options', json={'title':'T', 'options':options}).status_code == 422
    assert voter.post(base + '/api/auth', json={'secret':'x'*40}).status_code == 403
    other, _ = session(owner)
    assert voter.get(other + '/api/results').status_code == 403
    assert voter.post('/api/sessions', json={}, headers={'Origin':'https://attacker.example'}).status_code == 403
    assert voter.post('/api/sessions', content='x').status_code == 415
    assert voter.post('/api/sessions', content='x'*17000, headers={'Content-Type':'application/json'}).status_code == 413


def test_failed_count_rolls_back_and_abstention(clients, monkeypatch):
    owner, voter, _, _ = clients
    base, _ = session(owner)
    publish(owner, base)
    voter.get(base + '/vote')
    with monkeypatch.context() as patch:
        def broken(*args): raise TimeoutError('native timeout')
        patch.setattr(module, 'count', broken)
        assert voter.post(base + '/api/ballots', json={'ranking':[0]}).status_code == 503
    assert owner.get(base + '/api/results').json()['ballot_count'] == 0
    assert voter.post(base + '/api/ballots', json={'ranking':[]}).status_code == 200
    result = owner.get(base + '/api/results').json()
    assert result['ballot_count'] == 1 and result['winner'] == -1


def test_concurrent_submissions_and_close(clients):
    owner, voter, app, path = clients
    base, _ = session(owner)
    publish(owner, base)
    voter.get(base + '/vote')
    with ThreadPoolExecutor(max_workers=3) as pool:
        responses = list(pool.map(lambda _: voter.post(base + '/api/ballots', json={'ranking':[0]}), range(3)))
    assert all(response.status_code == 200 for response in responses)
    assert owner.get(base + '/api/results').json()['ballot_count'] == 1
    with TestClient(app) as next_voter:
        next_voter.get(base + '/vote')
        with ThreadPoolExecutor(max_workers=2) as pool:
            vote = pool.submit(next_voter.post, base + '/api/ballots', json={'ranking':[1]})
            close = pool.submit(owner.post, base + '/api/close', json={})
            assert close.result().status_code == 200
            assert vote.result().status_code in (200,409)
        result = owner.get(base + '/api/results').json()
        assert result['status'] == 'closed'
        with sqlite3.connect(path) as db:
            ballots = db.execute('SELECT count(*) FROM ballots').fetchone()[0]
        assert result['ballot_count'] == ballots


def test_simultaneous_distinct_voters(clients):
    owner, _, app, _ = clients
    base, _ = session(owner)
    publish(owner, base)
    with TestClient(app) as first, TestClient(app) as second:
        first.get(base + '/vote'); second.get(base + '/vote')
        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(first.post, base + '/api/ballots', json={'ranking':[0]})
            b = pool.submit(second.post, base + '/api/ballots', json={'ranking':[1]})
            assert a.result().status_code == b.result().status_code == 200
    result = owner.get(base + '/api/results').json()
    assert result['ballot_count'] == 2 and result['winner'] == 0


def test_security_headers_and_cookies(tmp_path):
    with TestClient(create_app(tmp_path / 'secure.sqlite')) as owner:
        base, _ = session(owner)
        response = owner.get(base + '/owner')
        assert response.headers['cache-control'] == 'no-store'
        assert response.headers['referrer-policy'] == 'no-referrer'
        assert "frame-ancestors 'none'" in response.headers['content-security-policy']
        cookie = list(owner.cookies.jar)[0]
        assert cookie.secure and cookie.path == base


def test_cross_poll_owner_cookie(clients):
    owner, voter, _, _ = clients
    base, secret = session(owner)
    second, _ = session(owner)
    # A valid session cookie for one nonce must not grant access to another.
    first_cookie = next(c.value for c in owner.cookies.jar if c.path == base)
    voter.cookies.set('owner', first_cookie, path=second)
    assert voter.get(second + '/api/results').status_code == 403


@pytest.mark.parametrize(('n','ballots','winner'), [
    (0, [], -1), (3, [], -1), (3, [[],[]], -1),
    (3, [[0],[0],[0],[1],[1],[2,1],[2,1]], 1),
    (3, [[0],[1],[2]], 0), (2, [[0],[1]], 0),
    (3, [[2],[]], 2), (1, [[0]], 0),
    (3, [[0],[0],[1],[2,1]], 0),
])
def test_native_cases(n, ballots, winner):
    assert count(n, ballots) == winner
    assert count(n, list(reversed(ballots))) == winner


def test_health(clients):
    assert clients[0].get('/health').json() == {'status':'ok'}


def test_native_preparation_and_pareto_guard(monkeypatch):
    from types import SimpleNamespace
    import web.counting as counting
    payloads = []
    def injected(*args, **kwargs):
        payloads.append(kwargs['input'])
        return SimpleNamespace(stdout='0\n')
    monkeypatch.setattr(counting.subprocess, 'run', injected)
    ballots = [[1, 0], [1]]
    assert counting.count(2, ballots) == -1
    assert payloads == ['2 2 2 1\n1 -1 1 0\n']
    assert ballots == [[1, 0], [1]]


def test_auth_rate_limit_and_secret_storage(clients):
    owner, voter, _, path = clients
    base, secret = session(owner)
    with sqlite3.connect(path) as con:
        assert secret not in str(con.execute('SELECT * FROM polls').fetchall())
    for _ in range(59):
        assert voter.post(base + '/api/auth', json={'secret':'x'*40}).status_code == 403
    assert voter.post(base + '/api/auth', json={'secret':'x'*40}).status_code == 429


def test_option_text_is_escaped(clients):
    owner, voter, _, _ = clients
    base, _ = session(owner)
    owner.put(base + '/api/options', json={'title':'<script>alert(1)</script>', 'options':['<img src=x onerror=alert(1)>','B']})
    owner.post(base + '/api/publish', json={})
    response = voter.get(base + '/vote')
    assert '<img src=x' not in response.text
    assert '&lt;img' in response.text


def test_static_assets_complete(clients):
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / 'web' / 'static'
    client = clients[0]
    for asset in ['app.js', 'style.css', 'cjr-minus-logo.jpg', 'qrcode.js', 'link-qr.js']:
        response = client.get('/static/' + asset)
        assert response.status_code == 200
        assert response.content == (root / asset).read_bytes()
        assert int(response.headers['content-length']) == len(response.content)
    assert client.get('/static/app.py').status_code == 404


@pytest.mark.parametrize('closed', [False, True])
def test_clear_session_deletes_only_authorized_poll(clients, closed):
    owner, voter, app, path = clients
    base, secret = session(owner)
    publish(owner, base)
    voter.get(base + '/vote')
    assert voter.post(base + '/api/ballots', json={'ranking': [1]}).status_code == 200
    if closed:
        owner.post(base + '/api/close', json={})
    assert voter.request('DELETE', base + '/api/session', json={}).status_code == 403
    other, _ = session(owner)
    publish(owner, other)
    # The owner of another session cannot clear this poll with its own cookie.
    with TestClient(app) as wrong_owner:
        other_cookie = next(c.value for c in owner.cookies.jar if c.path == other and c.name == 'owner')
        wrong_owner.cookies.set('owner', other_cookie, path=base)
        assert wrong_owner.request('DELETE', base + '/api/session', json={}).status_code == 403
    response = owner.request('DELETE', base + '/api/session', json={})
    assert response.status_code == 200 and response.json() == {'cleared': True}
    assert any('owner=' in value and 'Max-Age=0' in value for value in response.headers.get_list('set-cookie'))
    assert owner.get(base + '/api/results').status_code == 404
    assert voter.get(base + '/vote').status_code == 404
    assert voter.post(base + '/api/ballots', json={'ranking': [0]}).status_code == 404
    assert owner.post(base + '/api/auth', json={'secret': secret}).status_code == 404
    assert owner.get(other + '/api/results').json()['status'] == 'open'
    with sqlite3.connect(path) as con:
        for table in ['polls', 'ballots', 'voters', 'owner_sessions']:
            assert con.execute(f'SELECT count(*) FROM {table} WHERE nonce=?', (module.session_id(base.split('/s/')[1]),)).fetchone()[0] == 0
        assert con.execute("SELECT count(*) FROM rate_limits WHERE bucket LIKE ?", ('auth:' + module.session_id(base.split('/s/')[1]) + ':%',)).fetchone()[0] == 0
    with TestClient(create_app(path, secure_cookies=False)) as reopened:
        assert reopened.get(base + '/owner').status_code == 404
        assert 'built with cjr-' in reopened.get(base + '/owner').text
    assert 'Session data cleared.' in owner.get('/?cleared=1').text


def test_clear_session_racing_vote(clients):
    owner, voter, _, path = clients
    base, _ = session(owner)
    publish(owner, base)
    voter.get(base + '/vote')
    with ThreadPoolExecutor(max_workers=2) as pool:
        vote = pool.submit(voter.post, base + '/api/ballots', json={'ranking':[0]})
        clear = pool.submit(owner.request, 'DELETE', base + '/api/session', json={})
        assert clear.result().status_code == 200
        assert vote.result().status_code in (200, 404)
    with sqlite3.connect(path) as con:
        assert con.execute('SELECT count(*) FROM ballots').fetchone()[0] == 0
        assert con.execute('SELECT count(*) FROM polls').fetchone()[0] == 0


def test_qr_controls_only_on_owner_page(clients):
    owner, voter, _, _ = clients
    base, _ = session(owner)
    publish(owner, base)
    owner_page = owner.get(base + '/owner').text
    assert 'id="owner-qr"' in owner_page and 'id="vote-qr"' in owner_page
    assert owner_page.index('/static/qrcode.js') < owner_page.index('/static/link-qr.js') < owner_page.index('/static/app.js')
    assert 'keep this QR code private' in owner_page
    public_page = voter.get(base + '/vote').text
    assert 'id="owner-qr"' not in public_page
    assert '/static/qrcode.js' not in public_page


@pytest.mark.parametrize('limit', [0,1,2,3])
def test_native_top_choices(limit):
    ballots = [[0],[0],[0],[1],[1],[2,1],[2,1]]
    assert count_choices(3, ballots, limit) == [1,0,2][:limit]
    assert count_choices(3, ballots[::-1], limit) == [1,0,2][:limit]
    assert ballots[-1] == [2,1]
    assert count_choices(3, [[],[]], limit) == []
    assert count_choices(3, [[2]], limit) == [2][:limit]


@pytest.mark.parametrize('limit', [-1,4,True,'2',1.5])
def test_native_top_invalid_limits(limit):
    with pytest.raises(ValueError):
        count_choices(3, [[0]], limit)


def test_multi_choice_poll_persistence_and_privacy(clients):
    owner, voter, app, path = clients
    base, secret = session(owner)
    assert owner.put(base + '/api/options', json={
        'title':'Top three', 'options':['A','B','C'], 'selection_count':3}).status_code == 200
    assert owner.post(base + '/api/publish', json={}).status_code == 200
    for ranking in [[0],[0],[0],[1],[1],[2,1],[2,1]]:
        with TestClient(app) as person:
            page = person.get(base + '/vote')
            assert 'up to 3' in page.text
            assert person.post(base + '/api/ballots', json={'ranking':ranking}).status_code == 200
            public = person.get(base + '/api/options').json()
            assert public['selection_count'] == 3 and 'winners' not in public and 'winner' not in public
            assert person.get(base + '/api/results').status_code == 403
    result = owner.get(base + '/api/results').json()
    assert result['winners'] == [1,0,2] and result['winner'] == 1
    assert result['selection_count'] == 3 and result['ballot_count'] == 7
    assert owner.put(base + '/api/options', json={
        'title':'Changed', 'options':['A','B','C'], 'selection_count':1}).status_code == 409
    owner.post(base + '/api/close', json={})
    with TestClient(create_app(path, secure_cookies=False)) as restored:
        restored.post(base + '/api/auth', json={'secret':secret})
        result = restored.get(base + '/api/results').json()
        assert result['status'] == 'closed' and result['winners'] == [1,0,2]


@pytest.mark.parametrize('limit', [0,-1,4,True,'2',1.5])
def test_poll_selection_limit_validation(clients, limit):
    owner, voter, _, _ = clients
    base, _ = session(owner)
    draft = {'title':'T', 'options':['A','B','C'], 'selection_count':limit}
    assert owner.put(base + '/api/options', json=draft).status_code == 422


def test_multi_count_failure_rolls_back(clients, monkeypatch):
    owner, voter, _, _ = clients
    base, _ = session(owner)
    owner.put(base + '/api/options', json={'title':'T','options':['A','B'],'selection_count':2})
    owner.post(base + '/api/publish', json={})
    voter.get(base + '/vote')
    def broken(*args): raise TimeoutError('timeout')
    monkeypatch.setattr(module, 'count_choices', broken)
    assert voter.post(base + '/api/ballots', json={'ranking':[0,1]}).status_code == 503
    result = owner.get(base + '/api/results').json()
    assert result['ballot_count'] == 0 and result['winners'] == []


def test_legacy_database_migration(tmp_path):
    path = tmp_path / 'legacy.sqlite'
    secret = 's' * 40
    with sqlite3.connect(path) as con:
        con.execute('''CREATE TABLE polls (
            nonce TEXT PRIMARY KEY,owner_hash TEXT NOT NULL,title TEXT NOT NULL,options TEXT NOT NULL,
            status TEXT NOT NULL,winner INTEGER NOT NULL,ballot_count INTEGER NOT NULL,created REAL NOT NULL)''')
        con.execute('INSERT INTO polls VALUES (?,?,?,?,?,?,?,?)',
                    ('legacy',module.digest(secret),'Old poll','["A","B"]','closed',1,1,0))
    with TestClient(create_app(path, secure_cookies=False)) as owner:
        assert owner.post('/s/legacy/api/auth', json={'secret':secret}).status_code == 200
        result = owner.get('/s/legacy/api/results').json()
        assert result['winners'] == [1] and result['selection_count'] == 1 and result['status'] == 'closed'


def test_deployed_version_reports_railway_commit(clients, monkeypatch):
    from pathlib import Path
    import hashlib
    monkeypatch.setenv('RAILWAY_GIT_COMMIT_SHA', 'a'*40)
    monkeypatch.setenv('RAILWAY_DEPLOYMENT_ID', 'review-deployment')
    result = clients[0].get('/version').json()
    assert result['repository'] == 'https://github.com/danghica/cjr-voting-web'
    assert result['commit'] == 'a'*40
    assert result['commit_url'].endswith('/commit/'+'a'*40)
    assert result['deployment_id'] == 'review-deployment'
    expected = hashlib.sha256((Path(__file__).resolve().parents[1]/'ranked_choice.cj').read_bytes()).hexdigest()
    assert result['algorithm_sha256'] == expected
    monkeypatch.delenv('RAILWAY_GIT_COMMIT_SHA')
    assert clients[0].get('/version').json()['commit'] is None
