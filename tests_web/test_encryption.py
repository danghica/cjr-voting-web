import json
import secrets
import sqlite3
import time

from fastapi.testclient import TestClient
import pytest

from web.app import create_app, digest
from web.storage import EncryptedDataError, initialize, seal, session_id, unseal


def start(client):
    link = client.post('/api/sessions', json={}).json()['owner_path']
    path, secret = link.split('#')
    base = path.removesuffix('/owner')
    nonce = base.split('/')[-1]
    assert client.post(base + '/api/auth', json={'secret': secret}).status_code == 200
    return base, nonce, secret


def publish(client, base):
    assert client.put(base + '/api/options', json={
        'title': 'CONFIDENTIAL-POLL-9385', 'options': ['PRIVATE-OPTION-ALPHA', 'PRIVATE-OPTION-BETA'],
        'selection_count': 2}).status_code == 200
    assert client.post(base + '/api/publish', json={}).status_code == 200


def assert_no_plaintext(path, values):
    # Include freelist pages and any currently existing WAL/SHM, not only rows.
    for file in path.parent.glob(path.name + '*'):
        contents = file.read_bytes()
        for value in values:
            assert value.encode() not in contents, (file.name, value[:12])


def test_nonce_key_and_authenticated_context():
    nonce = secrets.token_urlsafe(24)
    data = {'title': 'Secret', 'ranking': [1, 0]}
    first = seal(nonce, 'poll', '', data)
    second = seal(nonce, 'poll', '', data)
    assert first != second
    assert unseal(nonce, 'poll', '', first) == data
    for key, kind, identity, ciphertext in [
        ('wrong-nonce', 'poll', '', first),
        (nonce, 'ballot', '', first),
        (nonce, 'poll', 'wrong-row', first),
        (nonce, 'poll', '', first[:-1] + bytes([first[-1] ^ 1])),
        (nonce, 'poll', '', b'plaintext'),
        (nonce, 'poll', '', b'\x02' + first[1:]),
    ]:
        with pytest.raises(EncryptedDataError):
            unseal(key, kind, identity, ciphertext)


def test_only_encrypted_poll_contents_and_hashed_lookup_persist(tmp_path):
    path = tmp_path / 'encrypted.sqlite'
    app = create_app(path, secure_cookies=False)
    with TestClient(app) as owner, TestClient(app) as voter:
        base, nonce, secret = start(owner)
        publish(owner, base)
        voter.get(base + '/vote')
        assert voter.post(base + '/api/ballots', json={'ranking': [1, 0]}).status_code == 200
        assert owner.get(base + '/api/results').json()['winners'] == [1, 0]
        with sqlite3.connect(path) as con:
            columns = [row[1] for row in con.execute('PRAGMA table_info(polls)')]
            assert columns == ['nonce', 'payload']
            row = con.execute('SELECT nonce,payload FROM polls').fetchone()
            assert row[0] == session_id(nonce) and isinstance(row[1], bytes)
            assert unseal(nonce, 'poll', '', row[1])['title'] == 'CONFIDENTIAL-POLL-9385'
            ballot = con.execute('SELECT voter_hash,ranking FROM ballots').fetchone()
            assert unseal(nonce, 'ballot', ballot[0], ballot[1]) == [1, 0]
            expiry = con.execute('SELECT token_hash,expires FROM owner_sessions').fetchone()
            assert isinstance(expiry[1], bytes)
            assert unseal(nonce, 'owner-session', expiry[0], expiry[1]) > time.time()
        assert_no_plaintext(path, [nonce, secret, 'CONFIDENTIAL-POLL-9385', 'PRIVATE-OPTION-ALPHA', digest(secret)])
    # No key registry is needed to restore this session after restart.
    with TestClient(create_app(path, secure_cookies=False)) as restored:
        assert restored.post(base + '/api/auth', json={'secret': secret}).status_code == 200
        assert restored.get(base + '/api/results').json()['winners'] == [1, 0]


def test_database_tampering_fails_closed_and_does_not_accept_vote(tmp_path):
    path = tmp_path / 'tampered.sqlite'
    app = create_app(path, secure_cookies=False)
    with TestClient(app) as owner, TestClient(app) as voter, TestClient(app) as late:
        base, nonce, _ = start(owner)
        publish(owner, base)
        voter.get(base + '/vote')
        voter.post(base + '/api/ballots', json={'ranking': [0]})
        late.get(base + '/vote')
        with sqlite3.connect(path) as con:
            con.execute('UPDATE ballots SET ranking=?', (b'corrupted',))
        response = late.post(base + '/api/ballots', json={'ranking': [1]})
        assert response.status_code == 503
        assert owner.get(base + '/api/results').json()['ballot_count'] == 1
        with sqlite3.connect(path) as con:
            assert con.execute('SELECT count(*) FROM ballots').fetchone()[0] == 1
            con.execute('UPDATE polls SET payload=? WHERE nonce=?', (b'corrupted', session_id(nonce)))
        assert owner.get(base + '/api/results').status_code == 503
        page = owner.get(base + '/owner')
        assert page.status_code == 503 and 'built with cjr-' in page.text


def legacy_database(path):
    nonce, secret = secrets.token_urlsafe(24), secrets.token_urlsafe(32)
    owner_token, voter_token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    with sqlite3.connect(path) as con:
        con.executescript('''
        PRAGMA journal_mode=WAL;
        CREATE TABLE polls (nonce TEXT PRIMARY KEY,owner_hash TEXT NOT NULL,title TEXT NOT NULL,options TEXT NOT NULL,
          status TEXT NOT NULL,winner INTEGER NOT NULL,ballot_count INTEGER NOT NULL,created REAL NOT NULL,
          selection_count INTEGER NOT NULL,winners TEXT NOT NULL);
        CREATE TABLE owner_sessions (token_hash TEXT PRIMARY KEY,nonce TEXT NOT NULL REFERENCES polls(nonce),expires REAL NOT NULL);
        CREATE TABLE voters (token_hash TEXT PRIMARY KEY,nonce TEXT NOT NULL REFERENCES polls(nonce));
        CREATE TABLE ballots (nonce TEXT NOT NULL REFERENCES polls(nonce),voter_hash TEXT NOT NULL REFERENCES voters(token_hash),ranking TEXT NOT NULL,PRIMARY KEY(nonce,voter_hash));
        CREATE TABLE rate_limits (bucket TEXT PRIMARY KEY,started REAL NOT NULL,attempts INTEGER NOT NULL);
        ''')
        con.execute('INSERT INTO polls VALUES (?,?,?,?,?,?,?,?,?,?)',
                    (nonce, digest(secret), 'LEGACY-SECRET-POLL', '["LEGACY-ALPHA","LEGACY-BETA"]', 'open', 1, 1, 0, 2, '[1,0]'))
        con.execute('INSERT INTO owner_sessions VALUES (?,?,?)', (digest(owner_token), nonce, time.time()+3600))
        con.execute('INSERT INTO voters VALUES (?,?)', (digest(voter_token), nonce))
        con.execute('INSERT INTO ballots VALUES (?,?,?)', (nonce, digest(voter_token), '[1,0]'))
        con.execute('INSERT INTO rate_limits VALUES (?,?,?)', ('auth:'+nonce+':'+digest('testclient'), time.time(), 1))
    return nonce, secret, owner_token, voter_token


def test_legacy_migration_preserves_links_ballots_cookies_and_cleans_plaintext(tmp_path):
    path = tmp_path / 'legacy.sqlite'
    nonce, secret, owner_token, voter_token = legacy_database(path)
    base = '/s/' + nonce
    with TestClient(create_app(path, secure_cookies=False)) as owner, TestClient(create_app(path, secure_cookies=False)) as voter:
        owner.cookies.set('owner', owner_token, path=base)
        voter.cookies.set('voter', voter_token, path=base)
        result = owner.get(base + '/api/results').json()
        assert result['winners'] == [1, 0] and result['ballot_count'] == 1
        assert voter.get(base + '/api/options').json()['submitted'] is True
        assert voter.post(base + '/api/ballots', json={'ranking': [0]}).status_code == 200
        assert owner.get(base + '/api/results').json()['ballot_count'] == 1
        assert owner.post(base + '/api/auth', json={'secret': secret}).status_code == 200
        assert_no_plaintext(path, [nonce, 'LEGACY-SECRET-POLL', 'LEGACY-ALPHA', digest(secret)])
        with sqlite3.connect(path) as con:
            assert con.execute('PRAGMA foreign_key_check').fetchall() == []
            assert con.execute('PRAGMA user_version').fetchone()[0] == 2
            assert con.execute('SELECT count(*) FROM ballots').fetchone()[0] == 1
        with TestClient(create_app(path, secure_cookies=False)) as new_voter:
            new_voter.get(base + '/vote')
            assert new_voter.post(base + '/api/ballots', json={'ranking': [0, 1]}).status_code == 200
        assert owner.get(base + '/api/results').json()['winners'] == [0, 1]
        assert owner.post(base + '/api/close', json={}).status_code == 200
    with TestClient(create_app(path, secure_cookies=False)) as restored:
        assert restored.post(base + '/api/auth', json={'secret': secret}).status_code == 200
        assert restored.get(base + '/api/results').json()['status'] == 'closed'
        assert restored.request('DELETE', base + '/api/session', json={}).status_code == 200
        assert restored.get(base + '/vote').status_code == 404


def test_migration_failure_is_atomic_and_recoverable(tmp_path, monkeypatch):
    import web.storage as storage
    path = tmp_path / 'recover.sqlite'
    nonce, secret, _, _ = legacy_database(path)
    original = storage.seal
    def fail_ballot(nonce, kind, identity, value):
        if kind == 'ballot':
            raise RuntimeError('Injected migration failure')
        return original(nonce, kind, identity, value)
    with monkeypatch.context() as patch:
        patch.setattr(storage, 'seal', fail_ballot)
        with pytest.raises(RuntimeError, match='Injected migration failure'):
            with TestClient(create_app(path, secure_cookies=False)):
                pass
    with sqlite3.connect(path) as con:
        assert con.execute('SELECT nonce,title FROM polls').fetchone() == (nonce, 'LEGACY-SECRET-POLL')
        assert con.execute('SELECT ranking FROM ballots').fetchone()[0] == '[1,0]'
        assert not con.execute("SELECT name FROM sqlite_master WHERE name LIKE '%_encrypted'").fetchall()
    with TestClient(create_app(path, secure_cookies=False)) as owner:
        assert owner.post('/s/'+nonce+'/api/auth', json={'secret':secret}).status_code == 200


def test_pending_migration_cleanup_resumes_without_changing_ciphertext(tmp_path):
    path = tmp_path / 'cleanup.sqlite'
    with TestClient(create_app(path, secure_cookies=False)) as owner:
        base, nonce, secret = start(owner)
    with sqlite3.connect(path) as con:
        payload = con.execute('SELECT payload FROM polls').fetchone()[0]
        con.execute('PRAGMA user_version=1')
    with TestClient(create_app(path, secure_cookies=False)) as owner:
        assert owner.post(base + '/api/auth', json={'secret': secret}).status_code == 200
    with sqlite3.connect(path) as con:
        assert con.execute('PRAGMA user_version').fetchone()[0] == 2
        assert con.execute('SELECT payload FROM polls').fetchone()[0] == payload


def test_database_and_voting_nonce_suffice_without_owner_authorization(tmp_path):
    path = tmp_path / 'admin-read-example.sqlite'
    app = create_app(path, secure_cookies=False)
    with TestClient(app) as owner, TestClient(app) as voter:
        base, nonce, _ = start(owner)
        publish(owner, base)
        voter.get(base + '/vote')
        assert voter.post(base + '/api/ballots', json={'ranking': [1, 0]}).status_code == 200
        assert voter.get(base + '/api/results').status_code == 403
        # Model the operator's database read, not a privileged application API.
        # No owner secret, owner cookie, or key captured from owner RAM is used.
        with sqlite3.connect(path) as con:
            encrypted_poll = con.execute('SELECT payload FROM polls WHERE nonce=?', (session_id(nonce),)).fetchone()[0]
            voter_hash, encrypted_ballot = con.execute('SELECT voter_hash,ranking FROM ballots WHERE nonce=?', (session_id(nonce),)).fetchone()
        decoded_poll = unseal(nonce, 'poll', '', encrypted_poll)
        assert decoded_poll['title'] == 'CONFIDENTIAL-POLL-9385'
        assert json.loads(decoded_poll['winners']) == [1, 0]
        assert unseal(nonce, 'ballot', voter_hash, encrypted_ballot) == [1, 0]
