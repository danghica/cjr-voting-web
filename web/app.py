from contextlib import asynccontextmanager, contextmanager
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import secrets
import sqlite3
import time
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from starlette.exceptions import HTTPException as StarletteHTTPException

from web.counting import count, count_choices, MAX_OPTIONS, MAX_BALLOTS
from web.storage import EncryptedDataError, initialize, seal, session_id, unseal

ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger(__name__)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Draft(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str = Field(min_length=1, max_length=200)
    options: list[str] = Field(min_length=2, max_length=MAX_OPTIONS)
    selection_count: StrictInt = Field(default=1, ge=1, le=MAX_OPTIONS)


class Credential(BaseModel):
    secret: str = Field(min_length=30, max_length=128)


class Ballot(BaseModel):
    model_config = ConfigDict(extra='forbid')
    ranking: list[StrictInt] = Field(max_length=MAX_OPTIONS)


def create_app(database=None, secure_cookies=None):
    db_path = Path(database or os.environ.get('DATABASE_PATH', 'voting.sqlite'))
    secure = secure_cookies if secure_cookies is not None else os.environ.get('COOKIE_SECURE', '1') == '1'

    @contextmanager
    def db(write=False):
        con = sqlite3.connect(db_path, timeout=30)
        con.row_factory = sqlite3.Row
        try:
            con.execute('PRAGMA foreign_keys=ON')
            con.execute('PRAGMA secure_delete=ON')
            if write:
                con.execute('BEGIN IMMEDIATE')
            yield con
            con.commit()
        except BaseException:
            con.rollback()
            raise
        finally:
            con.close()

    @asynccontextmanager
    async def lifespan(app):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with db() as con:
            con.execute('PRAGMA journal_mode=WAL')
            initialize(con)
        logging.getLogger('uvicorn.error').info('Encrypted session storage ready (schema version 2)')
        yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    @app.get('/static/{asset}')
    def static_asset(asset: str):
        # Explicit assets avoid sendfile/streaming incompatibilities with middleware.
        types = {'app.js': 'text/javascript', 'qrcode.js': 'text/javascript', 'link-qr.js': 'text/javascript', 'style.css': 'text/css', 'cjr-minus-logo.jpg': 'image/jpeg'}
        if asset not in types:
            raise HTTPException(404, 'This asset could not be found.')
        return Response((ROOT / 'static' / asset).read_bytes(), media_type=types[asset])

    templates = Jinja2Templates(directory=ROOT / 'templates')

    def page(request, view, **context):
        return templates.TemplateResponse(request=request, name='page.html', context={'view': view, **context})

    def poll(con, nonce):
        row = con.execute('SELECT payload FROM polls WHERE nonce=?', (session_id(nonce),)).fetchone()
        if row is None:
            raise HTTPException(404, 'This voting session could not be found.')
        return unseal(nonce, 'poll', '', row['payload'])

    def save_poll(con, nonce, row):
        con.execute('UPDATE polls SET payload=? WHERE nonce=?', (seal(nonce, 'poll', '', row), session_id(nonce)))

    def owner(con, request, nonce):
        row = poll(con, nonce)
        token = request.cookies.get('owner', '')
        session = con.execute('SELECT expires FROM owner_sessions WHERE token_hash=? AND nonce=?', (digest(token), session_id(nonce))).fetchone()
        if not session or unseal(nonce, 'owner-session', digest(token), session['expires']) <= time.time():
            raise HTTPException(403, 'Open your private owner link to access this session.')
        return row

    def set_cookie(response, name, value, nonce):
        response.set_cookie(name, value, max_age=365 * 86400, secure=secure, httponly=True,
                            samesite='strict', path=f'/s/{nonce}')

    def throttle(con, key, limit):
        now = time.time()
        con.execute('DELETE FROM rate_limits WHERE started<?', (now - 3600,))
        row = con.execute('SELECT * FROM rate_limits WHERE bucket=?', (key,)).fetchone()
        if row and row['attempts'] >= limit:
            raise HTTPException(429, 'Too many attempts. Please try again later.')
        con.execute('INSERT INTO rate_limits VALUES (?,?,1) ON CONFLICT(bucket) DO UPDATE SET attempts=attempts+1', (key, now))

    @app.middleware('http')
    async def protections(request, call_next):
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            origin = request.headers.get('origin')
            origin_host = urlsplit(origin).netloc if origin else None
            if (origin and origin_host != request.headers.get('host')) or request.headers.get('sec-fetch-site') == 'cross-site':
                response = JSONResponse({'detail': 'Cross-site requests are not allowed.'}, status_code=403)
            elif request.headers.get('content-type', '').split(';')[0] != 'application/json':
                response = JSONResponse({'detail': 'JSON request required.'}, status_code=415)
            else:
                # Bound even chunked requests before the JSON parser sees them.
                body = bytearray()
                async for chunk in request.stream():
                    body.extend(chunk)
                    if len(body) > 16384:
                        break
                if len(body) > 16384:
                    response = JSONResponse({'detail': 'Request too large.'}, status_code=413)
                else:
                    request._body = bytes(body)
                    response = await call_next(request)
        else:
            response = await call_next(request)
        response.headers.update({
            'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer',
            'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY',
            'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        })
        return response

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request, exc):
        if '/api/' in request.url.path or request.url.path == '/health':
            return JSONResponse({'detail': exc.detail}, status_code=exc.status_code)
        response = page(request, 'error', message=exc.detail, nonce=request.path_params.get('nonce'))
        response.status_code = exc.status_code
        return response

    @app.exception_handler(EncryptedDataError)
    async def encrypted_data_error(request, exc):
        return await http_error(request, HTTPException(503, 'Stored session data could not be verified. Please try again later.'))

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        return JSONResponse({'detail': 'Please check the submitted fields and try again.'}, status_code=422)

    @app.exception_handler(Exception)
    async def unexpected_error(request, exc):
        LOG.error('Unhandled %s', type(exc).__name__)
        if '/api/' in request.url.path or request.url.path == '/health':
            return JSONResponse({'detail': 'Something went wrong. Please try again.'}, status_code=500)
        response = page(request, 'error', message='Something went wrong. Please try again.')
        response.status_code = 500
        return response

    @app.get('/')
    def home(request: Request):
        return page(request, 'home')

    @app.post('/api/sessions')
    def start(request: Request):
        nonce, secret = secrets.token_urlsafe(24), secrets.token_urlsafe(32)
        with db(True) as con:
            throttle(con, 'start:' + digest(request.client.host), 30)
            payload = {'owner_hash': digest(secret), 'created': time.time(), 'title': '', 'options': '[]',
                       'status': 'draft', 'winner': -1, 'winners': '[]', 'selection_count': 1, 'ballot_count': 0}
            con.execute('INSERT INTO polls VALUES (?,?)', (session_id(nonce), seal(nonce, 'poll', '', payload)))
        return {'owner_path': f'/s/{nonce}/owner#{secret}'}

    @app.get('/s/{nonce}/owner')
    def owner_page(request: Request, nonce: str):
        with db() as con:
            poll(con, nonce)
        return page(request, 'owner', nonce=nonce)

    @app.post('/s/{nonce}/api/auth')
    def authenticate(request: Request, nonce: str, body: Credential):
        valid = False
        token = secrets.token_urlsafe(32)
        with db(True) as con:
            row = poll(con, nonce)
            throttle(con, 'auth:' + session_id(nonce) + ':' + digest(request.client.host), 60)
            valid = hmac.compare_digest(row['owner_hash'], digest(body.secret))
            if valid:
                for session in con.execute('SELECT token_hash,expires FROM owner_sessions WHERE nonce=?', (session_id(nonce),)).fetchall():
                    if unseal(nonce, 'owner-session', session['token_hash'], session['expires']) <= time.time():
                        con.execute('DELETE FROM owner_sessions WHERE token_hash=?', (session['token_hash'],))
                con.execute('INSERT INTO owner_sessions VALUES (?,?,?)',
                            (digest(token), session_id(nonce), seal(nonce, 'owner-session', digest(token), time.time() + 365 * 86400)))
        if not valid:
            raise HTTPException(403, 'The private owner link is invalid.')
        response = JSONResponse({'ok': True})
        set_cookie(response, 'owner', token, nonce)
        return response

    @app.get('/s/{nonce}/api/results')
    def results(request: Request, nonce: str):
        with db() as con:
            row = owner(con, request, nonce)
        return {key: json.loads(row[key]) if key in ('options','winners') else row[key]
                for key in ('title','options','status','winner','winners','selection_count','ballot_count')}

    @app.put('/s/{nonce}/api/options')
    def edit(request: Request, nonce: str, body: Draft):
        title = body.title.strip()
        options = [s.strip() for s in body.options]
        if not title or any(not s or len(s) > 120 for s in options) or len({s.casefold() for s in options}) != len(options):
            raise HTTPException(422, 'Use a title and 2–20 distinct options, each up to 120 characters.')
        if body.selection_count > len(options):
            raise HTTPException(422, 'The number of choices cannot exceed the number of options.')
        with db(True) as con:
            row = owner(con, request, nonce)
            if row['status'] != 'draft':
                raise HTTPException(409, 'Published options cannot be changed.')
            row.update(title=title, options=json.dumps(options), selection_count=body.selection_count)
            save_poll(con, nonce, row)
        return {'ok': True}

    @app.post('/s/{nonce}/api/publish')
    def publish(request: Request, nonce: str):
        with db(True) as con:
            row = owner(con, request, nonce)
            if row['status'] != 'draft':
                raise HTTPException(409, 'This session has already been published.')
            if len(json.loads(row['options'])) < 2:
                raise HTTPException(422, 'Save at least two options first.')
            row['status'] = 'open'
            save_poll(con, nonce, row)
        return {'vote_path': f'/s/{nonce}/vote'}

    def voter(con, request, nonce):
        token = request.cookies.get('voter', '')
        valid = con.execute('SELECT 1 FROM voters WHERE token_hash=? AND nonce=?', (digest(token), session_id(nonce))).fetchone()
        return digest(token) if valid else None

    @app.get('/s/{nonce}/vote')
    def vote_page(request: Request, nonce: str):
        fresh = None
        with db(True) as con:
            row = poll(con, nonce)
            if row['status'] == 'draft':
                raise HTTPException(404, 'Voting has not opened yet.')
            identity = voter(con, request, nonce)
            submitted = identity and con.execute('SELECT 1 FROM ballots WHERE nonce=? AND voter_hash=?', (session_id(nonce), identity)).fetchone()
            if not identity and row['status'] == 'open':
                fresh = secrets.token_urlsafe(32)
                con.execute('INSERT INTO voters VALUES (?,?)', (digest(fresh), session_id(nonce)))
        view = 'closed' if row['status'] == 'closed' else ('thanks' if submitted else 'vote')
        response = page(request, view, nonce=nonce, title=row['title'], options=json.loads(row['options']), selection_count=row['selection_count'])
        if fresh:
            set_cookie(response, 'voter', fresh, nonce)
        return response

    @app.get('/s/{nonce}/api/options')
    def public_options(request: Request, nonce: str):
        with db() as con:
            row = poll(con, nonce)
            if row['status'] == 'draft':
                raise HTTPException(404, 'Voting has not opened yet.')
            identity = voter(con, request, nonce)
            submitted = bool(identity and con.execute('SELECT 1 FROM ballots WHERE nonce=? AND voter_hash=?', (session_id(nonce), identity)).fetchone())
        return {'title': row['title'], 'options': json.loads(row['options']), 'status': row['status'],
                'submitted': submitted, 'selection_count': row['selection_count']}

    @app.post('/s/{nonce}/api/ballots')
    def submit(request: Request, nonce: str, body: Ballot):
        with db(True) as con:
            row = poll(con, nonce)
            identity = voter(con, request, nonce)
            if not identity:
                raise HTTPException(403, 'Open the voting page and enable cookies before submitting.')
            existing = con.execute('SELECT 1 FROM ballots WHERE nonce=? AND voter_hash=?', (session_id(nonce), identity)).fetchone()
            if existing:
                return {'submitted': True}
            if row['status'] != 'open':
                raise HTTPException(409, 'Voting is closed.')
            n = len(json.loads(row['options']))
            if len(body.ranking) != len(set(body.ranking)) or any(c < 0 or c >= n for c in body.ranking):
                raise HTTPException(422, 'Rank each selected option once.')
            if row['ballot_count'] >= MAX_BALLOTS:
                raise HTTPException(409, 'This poll has reached its ballot limit.')
            ballots = [unseal(nonce, 'ballot', b['voter_hash'], b['ranking']) for b in con.execute('SELECT voter_hash,ranking FROM ballots WHERE nonce=?', (session_id(nonce),))]
            ballots.append(body.ranking)
            try:
                if row['selection_count'] == 1:
                    winner = count(n, ballots)
                    winners = [winner] if winner >= 0 else []
                else:
                    winners = count_choices(n, ballots, row['selection_count'])
                    winner = winners[0] if winners else -1
            except Exception as exc:
                LOG.error('Native count failed: %s', type(exc).__name__)
                raise HTTPException(503, 'Your vote was not saved because counting is temporarily unavailable. Please retry.') from exc
            con.execute('INSERT INTO ballots VALUES (?,?,?)', (session_id(nonce), identity, seal(nonce, 'ballot', identity, body.ranking)))
            row.update(winner=winner, winners=json.dumps(winners), ballot_count=row['ballot_count'] + 1)
            save_poll(con, nonce, row)
        return {'submitted': True}

    @app.post('/s/{nonce}/api/close')
    def close(request: Request, nonce: str):
        with db(True) as con:
            row = owner(con, request, nonce)
            if row['status'] == 'draft':
                raise HTTPException(409, 'Publish this poll before closing it.')
            row['status'] = 'closed'
            save_poll(con, nonce, row)
        return {'status': 'closed'}

    @app.delete('/s/{nonce}/api/session')
    def clear_session(request: Request, nonce: str):
        with db(True) as con:
            owner(con, request, nonce)
            # Keep authorization, deletion and racing votes in one transaction.
            con.execute('DELETE FROM ballots WHERE nonce=?', (session_id(nonce),))
            con.execute('DELETE FROM voters WHERE nonce=?', (session_id(nonce),))
            con.execute('DELETE FROM owner_sessions WHERE nonce=?', (session_id(nonce),))
            prefix = 'auth:' + session_id(nonce) + ':'
            con.execute('DELETE FROM rate_limits WHERE substr(bucket,1,?)=?', (len(prefix), prefix))
            con.execute('DELETE FROM polls WHERE nonce=?', (session_id(nonce),))
        response = JSONResponse({'cleared': True})
        for name in ('owner', 'voter'):
            response.delete_cookie(name, path=f'/s/{nonce}', secure=secure, httponly=True, samesite='strict')
        return response

    @app.get('/version')
    def deployed_version():
        repository = 'https://github.com/danghica/cjr-voting-web'
        commit = os.environ.get('RAILWAY_GIT_COMMIT_SHA') or None
        algorithm = ROOT.parent / 'ranked_choice.cj'
        return {
            'repository': repository,
            'commit': commit,
            'commit_url': repository + '/commit/' + commit if commit else None,
            'deployment_id': os.environ.get('RAILWAY_DEPLOYMENT_ID') or None,
            'algorithm_sha256': hashlib.sha256(algorithm.read_bytes()).hexdigest(),
        }

    @app.get('/health')
    def health():
        try:
            with db() as con:
                con.execute('SELECT count(*) FROM polls').fetchone()
                if con.execute('PRAGMA user_version').fetchone()[0] != 2:
                    raise RuntimeError('Encrypted storage migration is incomplete')
            probe = secrets.token_urlsafe(24)
            if unseal(probe, 'health', '', seal(probe, 'health', '', True)) is not True:
                raise RuntimeError('Encryption self-test failed')
            if count(1, [[0]]) != 0:
                raise RuntimeError('Native runner failed')
            if count_choices(2, [[0,1]], 2) != [0,1]:
                raise RuntimeError('Multi-choice runner failed')
        except Exception as exc:
            LOG.error('Readiness failed: %s', exc)
            raise HTTPException(503, 'Service is not ready.') from exc
        return {'status': 'ok'}

    return app


app = create_app()
