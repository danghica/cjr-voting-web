"""Authenticated encryption at rest; session-link nonces are never persisted.

The server receives the nonce with each request and decrypts only in memory.
Indexes, relationships, ciphertext lengths and rate-limit bookkeeping are visible.
This is not end-to-end encryption or protection from a live server operator.
"""
import hashlib
import json
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

VERSION = b'\x01'
SCHEMA_VERSION = 2


class EncryptedDataError(Exception):
    """A record failed authenticated decryption; never fall back to plaintext."""


def session_id(nonce):
    return hashlib.sha256(b'cjr-voting-index:v1\0' + nonce.encode()).hexdigest()


def _cipher(nonce):
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
               info=b'cjr-voting-storage:v1').derive(nonce.encode())
    return AESGCM(key)


def _aad(nonce, kind, identity):
    return json.dumps(['cjr-voting-storage', 1, session_id(nonce), kind, identity],
                      separators=(',', ':')).encode()


def seal(nonce, kind, identity, value):
    # This random per-write IV is separate from the session-link nonce.
    iv = secrets.token_bytes(12)
    data = json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
    return VERSION + iv + _cipher(nonce).encrypt(iv, data, _aad(nonce, kind, identity))


def unseal(nonce, kind, identity, value):
    try:
        if not isinstance(value, bytes) or len(value) < 29 or value[:1] != VERSION:
            raise ValueError('Unsupported encrypted record')
        return json.loads(_cipher(nonce).decrypt(value[1:13], value[13:], _aad(nonce, kind, identity)))
    except (InvalidTag, ValueError, TypeError, UnicodeError) as exc:
        raise EncryptedDataError('Stored session data could not be verified.') from exc


def _schema(con, suffix=''):
    # Names below are internal constants, never user input.
    for sql in [
        f'CREATE TABLE polls{suffix} (nonce TEXT PRIMARY KEY, payload BLOB NOT NULL)',
        f'CREATE TABLE owner_sessions{suffix} (token_hash TEXT PRIMARY KEY, nonce TEXT NOT NULL REFERENCES polls{suffix}(nonce), expires BLOB NOT NULL)',
        f'CREATE TABLE voters{suffix} (token_hash TEXT PRIMARY KEY, nonce TEXT NOT NULL REFERENCES polls{suffix}(nonce))',
        f'CREATE TABLE ballots{suffix} (nonce TEXT NOT NULL REFERENCES polls{suffix}(nonce), voter_hash TEXT NOT NULL REFERENCES voters{suffix}(token_hash), ranking BLOB NOT NULL, PRIMARY KEY(nonce,voter_hash))',
    ]:
        con.execute(sql)


def initialize(con):
    """Atomically migrate all legacy rows, preserving links and credentials.

    Version 1 marks committed encryption pending compaction. On interruption,
    the next startup repeats compaction before marking version 2 ready.
    No plaintext backup is created by the application.
    """
    version = con.execute('PRAGMA user_version').fetchone()[0]
    if version > SCHEMA_VERSION:
        raise RuntimeError('Database schema is newer than this application')
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    con.execute('CREATE TABLE IF NOT EXISTS rate_limits (bucket TEXT PRIMARY KEY, started REAL NOT NULL, attempts INTEGER NOT NULL)')
    con.commit()
    if 'polls' not in tables:
        con.execute('BEGIN IMMEDIATE')
        _schema(con)
        con.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
        con.commit()
        return
    columns = {r[1] for r in con.execute('PRAGMA table_info(polls)')}
    if 'payload' not in columns:
        con.execute('BEGIN IMMEDIATE')
        _schema(con, '_encrypted')
        for row in con.execute('SELECT * FROM polls').fetchall():
            old = dict(row)
            nonce = old.pop('nonce')
            old.setdefault('selection_count', 1)
            old.setdefault('winners', json.dumps([old['winner']] if old['winner'] >= 0 else []))
            con.execute('INSERT INTO polls_encrypted VALUES (?,?)', (session_id(nonce), seal(nonce, 'poll', '', old)))
        for table in ('owner_sessions', 'voters', 'ballots'):
            if table not in tables:
                continue
            for row in con.execute(f'SELECT * FROM {table}').fetchall():
                nonce = row['nonce']
                sid = session_id(nonce)
                if table == 'owner_sessions':
                    con.execute('INSERT INTO owner_sessions_encrypted VALUES (?,?,?)',
                                (row['token_hash'], sid, seal(nonce, 'owner-session', row['token_hash'], row['expires'])))
                elif table == 'voters':
                    con.execute('INSERT INTO voters_encrypted VALUES (?,?)', (row['token_hash'], sid))
                else:
                    con.execute('INSERT INTO ballots_encrypted VALUES (?,?,?)',
                                (sid, row['voter_hash'], seal(nonce, 'ballot', row['voter_hash'], json.loads(row['ranking']))))
        for row in con.execute("SELECT bucket FROM rate_limits WHERE substr(bucket,1,5)='auth:'").fetchall():
            _, nonce, ip_hash = row['bucket'].split(':', 2)
            con.execute('UPDATE rate_limits SET bucket=? WHERE bucket=?',
                        ('auth:' + session_id(nonce) + ':' + ip_hash, row['bucket']))
        for table in ('ballots', 'voters', 'owner_sessions', 'polls'):
            con.execute(f'DROP TABLE IF EXISTS {table}')
        for table in ('polls', 'owner_sessions', 'voters', 'ballots'):
            con.execute(f'ALTER TABLE {table}_encrypted RENAME TO {table}')
        con.execute('PRAGMA user_version=1')
        con.commit()
        version = 1
    if version < SCHEMA_VERSION:
        # Remove obsolete plaintext pages and truncate the live WAL. If busy or
        # interrupted, fail startup and resume cleanup on the next attempt.
        checkpoint = con.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
        if checkpoint[0]:
            raise RuntimeError('Cannot finish encrypted database migration while database is busy')
        con.execute('VACUUM')
        checkpoint = con.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
        if checkpoint[0]:
            raise RuntimeError('Cannot finish encrypted database cleanup while database is busy')
        con.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
        con.commit()
