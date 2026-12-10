"""Exercise a deployed poll with distinct owner/voter HTTP sessions.

Usage: python scripts/smoke_deployment.py https://host [--restart /path/to/railway]
Creates one closed test poll; --clear removes it afterwards. Owner credentials remain only in process memory.
"""
import subprocess
import sys
import time
import httpx

url = sys.argv[1].rstrip('/')
with httpx.Client(base_url=url, timeout=30) as owner:
    assert owner.get('/health').status_code == 200
    response = owner.post('/api/sessions', json={})
    assert response.status_code == 200, response.text
    path, secret = response.json()['owner_path'].split('#')
    base = path.removesuffix('/owner')
    assert owner.post(base + '/api/auth', json={'secret':secret}).status_code == 200
    assert owner.put(base + '/api/options', json={'title':'Deployment verification', 'options':['Garden','Library','Cafe'],'selection_count':3}).status_code == 200
    assert owner.post(base + '/api/publish', json={}).status_code == 200
    for ranking in [[0],[0],[0],[1],[1],[2,1],[2,1]]:
        with httpx.Client(base_url=url, timeout=30) as voter:
            response = voter.get(base + '/vote')
            assert response.status_code == 200
            assert 'built with cjr-' in response.text and '/static/cjr-minus-logo.jpg' in response.text
            assert voter.get(base + '/api/results').status_code == 403
            assert voter.post(base + '/api/close', json={}).status_code == 403
            vote = voter.post(base + '/api/ballots', json={'ranking':ranking})
            assert vote.status_code == 200, vote.text
            assert voter.post(base + '/api/ballots', json={'ranking':ranking}).status_code == 200
            assert set(voter.get(base + '/api/options').json()) == {'title','options','status','submitted','selection_count'}
            assert 'Your vote' in voter.get(base + '/vote').text
    result = owner.get(base + '/api/results').json()
    assert result['ballot_count'] == 7 and result['winner'] == 1 and result['winners'] == [1,0,2] and result['selection_count'] == 3, result
    assert owner.post(base + '/api/close', json={}).status_code == 200
    with httpx.Client(base_url=url, timeout=30) as late:
        assert 'is made.' in late.get(base + '/vote').text
        assert late.post(base + '/api/ballots', json={'ranking':[0]}).status_code in (403,409)
    print('Passed live seven-voter top-three election, privacy and duplicate checks.', flush=True)
    if len(sys.argv) > 2 and sys.argv[2] == '--restart':
        subprocess.run([sys.argv[3], 'restart', '--project', '538ca183-c08e-4bc2-92b0-ad3e352501db', '--environment', 'production', '--service', 'voting', '--yes', '--json'], check=True, timeout=45)
        time.sleep(3)
        for attempt in range(45):
            try:
                if owner.get('/health').status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(1)
        else:
            raise RuntimeError('Service did not recover after restart')
    result = owner.get(base + '/api/results').json()
    assert result['status'] == 'closed' and result['ballot_count'] == 7 and result['winner'] == 1 and result['winners'] == [1,0,2], result
    # Check the original owner link still restores access in a new browser session.
    with httpx.Client(base_url=url, timeout=30) as restored:
        assert restored.post(base + '/api/auth', json={'secret':secret}).status_code == 200
        assert restored.get(base + '/api/results').json() == result
    if '--clear' in sys.argv:
        cleared = owner.request('DELETE', base + '/api/session', json={})
        assert cleared.status_code == 200 and cleared.json() == {'cleared': True}
        assert owner.get(base + '/api/results').status_code == 404
        assert owner.get(base + '/vote').status_code == 404
        assert owner.post(base + '/api/auth', json={'secret':secret}).status_code == 404
        assert 'Session data cleared.' in owner.get('/?cleared=1').text
        print('Passed owner-only session clearing and link invalidation.', flush=True)
    print('Passed deployed voting, privacy, repeat-submission, final-result and persistence checks.')
