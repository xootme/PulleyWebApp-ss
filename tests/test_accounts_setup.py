"""Wiring of the token model's accounts into the app (ADR-008,
accounts_setup.py). The accounts/tokens logic itself is tested in
cct_common; these check how this app switches it on, guards it, and
sends its sign-in email."""
import logging
import os
import re
import threading

import flask
import pytest

import uuid

from accounts_setup import _redact, describe_db, init_accounts, make_backup_alert, make_email_sender
from cct_common.settings import settings_for


def _fresh_app(tmp_path, *, enabled=True, live=False, sender=None, grant=10):
    app = flask.Flask(__name__)
    app.config['TESTING'] = True
    sent = []

    def default_sender(to, subject, body):
        sent.append((to, subject, body))
        return True, ''

    state = init_accounts(app, log_dir=str(tmp_path), enabled=enabled, live=live,
                          email_sender=sender or default_sender)
    if state.healthy:   # the grant is the business setting (cct_common.settings), not an argument
        settings_for(state.tokens.path).set('signup_grant', grant, by='test')
    return app, state, sent


def _token_from(body):
    return re.search(r'token=([^&\s]+)', body).group(1)


def test_disabled_registers_no_account_routes(tmp_path):
    app, state, _ = _fresh_app(tmp_path, enabled=False)
    assert not state.enabled and not state.healthy
    c = app.test_client()
    assert c.get('/api/account').status_code == 404
    assert c.post('/api/account/login-link', json={'email': 'a@example.com'}).status_code == 404
    assert not (tmp_path / 'accounts.sqlite3').exists()


def test_real_app_has_accounts_off_by_default(client, monkeypatch):
    # conftest's app is imported without TOKENS_ENABLED: the live site
    # must not grow sign-in routes until the flag is turned on.
    assert client.get('/api/account').status_code == 404
    assert client.post('/api/account/login-link', json={'email': 'a@example.com'}).status_code == 404


def test_enabled_email_sign_in_end_to_end(tmp_path):
    app, state, sent = _fresh_app(tmp_path, grant=10)
    assert state.healthy and state.problems == ()
    assert (tmp_path / 'accounts.sqlite3').exists()
    c = app.test_client()
    assert c.post('/api/account/login-link', json={'email': 'a@example.com'}).get_json() == {'ok': True}
    to, subject, body = sent[-1]
    assert to == 'a@example.com' and subject == 'Sign in to CheapCADTools'
    r = c.post('/account/login', data={'token': _token_from(body)})
    assert r.status_code == 303
    info = c.get('/api/account').get_json()
    assert info['email'] == 'a@example.com' and info['balance'] == 10


def test_ledger_rows_name_this_tool(tmp_path):
    # The admin dashboard's "last 5 uses" shows which CCT tool each spend
    # came from; every tool shares one ledger, so each must say it's itself.
    app, state, _ = _fresh_app(tmp_path)
    assert state.tokens.app == 'pulleys'
    acct = state.tokens.get_or_create_account('a@example.com', signup_grant=10)
    with state.tokens.charge(acct, 'k', 'svg'):
        pass
    with state.tokens._read() as db:
        assert db.execute("SELECT app FROM ledger WHERE kind = 'spend'").fetchone()[0] == 'pulleys'


def test_real_app_has_no_admin_page_with_accounts_off(client):
    # /admin is cct_common.admin, mounted only with accounts on (it signs in
    # through them); the old bearer-token page is gone.
    assert client.get('/admin').status_code == 404
    assert not os.path.exists(os.path.join(os.path.dirname(__file__), '..', 'admin_dashboard.html'))


def test_the_offer_answers(tmp_path):
    # /api/offer (cct_common 0.28.0): the business settings' grant, packs and prices, public,
    # read by the pages and the site's build
    app, _, _ = _fresh_app(tmp_path)
    r = app.test_client().get('/api/offer')
    assert r.status_code == 200
    assert isinstance(r.get_json()['signup_grant'], int)


def test_signup_grant_is_configurable(tmp_path):
    app, _, sent = _fresh_app(tmp_path, grant=25)
    c = app.test_client()
    c.post('/api/account/login-link', json={'email': 'a@example.com'})
    c.post('/account/login', data={'token': _token_from(sent[-1][2])})
    assert c.get('/api/account').get_json()['balance'] == 25


@pytest.mark.parametrize('live,secure', [(False, False), (True, True)])
def test_cookie_secure_flag_follows_live_mode(tmp_path, live, secure):
    app, _, sent = _fresh_app(tmp_path, live=live)
    c = app.test_client()
    c.post('/api/account/login-link', json={'email': 'a@example.com'})
    r = c.post('/account/login', data={'token': _token_from(sent[-1][2])})
    assert ('Secure' in r.headers['Set-Cookie']) is secure


def test_damaged_database_answers_503_and_touches_nothing(tmp_path):
    db = tmp_path / 'accounts.sqlite3'
    garbage = b'not a database' * 500
    db.write_bytes(garbage)
    app, state, sent = _fresh_app(tmp_path)
    assert state.enabled and not state.healthy and state.problems
    c = app.test_client()
    for r in (c.get('/api/account'),
              c.post('/api/account/login-link', json={'email': 'a@example.com'}),
              c.get('/account/login?token=x')):
        assert r.status_code == 503
        assert r.get_json()['code'] == 'ACCOUNTS_UNAVAILABLE'
    assert sent == []
    assert db.read_bytes() == garbage          # left as found, for restore/forensics


def test_damaged_database_leaves_other_routes_alone(tmp_path):
    (tmp_path / 'accounts.sqlite3').write_bytes(b'not a database' * 500)
    app, _, _ = _fresh_app(tmp_path)

    @app.route('/download/ping')
    def ping():
        return 'ok'

    assert app.test_client().get('/download/ping').data == b'ok'


# ── sign-in email sender ──────────────────────────────────────────────────

def test_sender_uses_resend_when_key_configured():
    calls = []
    send = make_email_sender(lambda *a: calls.append(a) or (True, ''), live=True,
                             has_key=True, logger=logging.getLogger('t'))
    assert send('a@example.com', 's', 'b') == (True, '')
    assert calls == [('a@example.com', 's', 'b')]


def test_sender_in_dev_without_key_logs_the_link(caplog):
    send = make_email_sender(lambda *a: pytest.fail('must not send'), live=False,
                             has_key=False, logger=logging.getLogger('t'))
    with caplog.at_level(logging.WARNING):
        assert send('a@example.com', 's', 'link: http://x/account/login?token=abc') == (True, '')
    assert 'token=abc' in caplog.text


def test_sender_live_without_key_fails_instead_of_pretending():
    send = make_email_sender(lambda *a: pytest.fail('must not send'), live=True,
                             has_key=False, logger=logging.getLogger('t'))
    ok, err = send('a@example.com', 's', 'b')
    assert ok is False and 'RESEND_API_KEY' in err


# ── scheduled backups ─────────────────────────────────────────────────────

def test_backups_run_when_enabled(tmp_path):
    app = flask.Flask(__name__)
    uploaded, done = [], threading.Event()

    def upload(path):
        uploaded.append(path)
        done.set()

    state = init_accounts(app, log_dir=str(tmp_path), enabled=True, live=False,
                          email_sender=lambda *a: (True, ''),
                          backup_dir=str(tmp_path / 'backups'),
                          backup_upload=upload, backup_first_delay_s=0)
    try:
        assert done.wait(10)
    finally:
        state.backup_stop.set()
    hourly = os.listdir(tmp_path / 'backups' / 'hourly')
    assert len(hourly) == 1 and hourly[0].startswith('accounts-')


def test_no_backups_without_a_backup_dir(tmp_path):
    _, state, _ = _fresh_app(tmp_path)
    assert state.healthy and state.backup_stop is None


def test_no_backups_of_a_damaged_database(tmp_path):
    (tmp_path / 'accounts.sqlite3').write_bytes(b'not a database' * 500)
    app = flask.Flask(__name__)
    state = init_accounts(app, log_dir=str(tmp_path), enabled=True, live=False,
                          email_sender=lambda *a: (True, ''),
                          backup_dir=str(tmp_path / 'backups'), backup_first_delay_s=0)
    assert not state.healthy and state.backup_stop is None
    assert not (tmp_path / 'backups').exists()


def test_damaged_database_sends_an_alert(tmp_path):
    (tmp_path / 'accounts.sqlite3').write_bytes(b'not a database' * 500)
    alerts = []
    init_accounts(flask.Flask(__name__), log_dir=str(tmp_path), enabled=True, live=False,
                  email_sender=lambda *a: (True, ''), backup_alert=alerts.append)
    assert len(alerts) == 1 and 'integrity check' in alerts[0] and '503' in alerts[0]


def test_backup_alert_logs_and_emails_when_address_set(caplog):
    sent = []
    alert = make_backup_alert(lambda *a: sent.append(a) or (True, ''),
                              alert_to='ops@example.com', logger=logging.getLogger('t'))
    with caplog.at_level(logging.ERROR):
        alert('No database backup in the last 7200 s')
    assert 'No database backup' in caplog.text
    assert sent == [('ops@example.com', 'CheapCADTools: database backup problem',
                     'No database backup in the last 7200 s')]


def test_backup_alert_without_address_only_logs(caplog):
    alert = make_backup_alert(lambda *a: pytest.fail('must not email'),
                              alert_to='', logger=logging.getLogger('t'))
    with caplog.at_level(logging.ERROR):
        alert('backup failed: disk full')
    assert 'disk full' in caplog.text


# ── inactivity: reminder emails and the daily run ─────────────────────────

def test_there_is_no_separate_free_token_reminder_any_more():
    # One expiry rule for every token (2026-09-26): only the account reminder.
    from accounts_setup import make_inactivity_notify
    sent = []
    notify = make_inactivity_notify(lambda *a: sent.append(a) or (True, ''),
                                    app_name='CheapCADTools', site_url='https://example.com/p')
    assert notify('a@example.com', 'free_tokens', 1_893_456_000, 7) is False
    assert sent == []


def test_account_closing_reminder_email_and_failed_send():
    from accounts_setup import make_inactivity_notify
    sent = []
    notify = make_inactivity_notify(lambda *a: sent.append(a) or (False, 'down'),
                                    app_name='CheapCADTools', site_url='https://example.com/p')
    assert notify('a@example.com', 'account', 1_893_456_000, 0) is False   # not sent -> nothing happens
    assert 'will be closed' in sent[0][1] and 'holds no tokens' in sent[0][2]


def test_account_closing_reminder_names_the_tokens_at_stake():
    from accounts_setup import make_inactivity_notify
    sent = []
    notify = make_inactivity_notify(lambda *a: sent.append(a) or (True, ''),
                                    app_name='CheapCADTools', site_url='https://example.com/p')
    assert notify('a@example.com', 'account', 1_893_456_000, 57) is True
    body = sent[0][2]
    assert 'the 57 tokens left in it will expire' in body
    assert 'refund of the unused tokens you bought' in body and 'https://example.com/p' in body
    assert "free tokens can't be refunded" in body


def test_daily_run_survives_a_failure(caplog):
    from accounts_setup import start_housekeeping
    runs, done = [], threading.Event()

    class Accounts:
        def housekeeping(self, notify):
            runs.append(notify)
            if len(runs) == 1:
                raise RuntimeError('db locked')
            done.set()
            return {'reminded': 1}

    stop = start_housekeeping(Accounts(), 'NOTIFY', logging.getLogger('t'),
                              interval_s=0.05, first_delay_s=0)
    try:
        assert done.wait(5)
    finally:
        stop.set()
    assert runs[:2] == ['NOTIFY', 'NOTIFY']
    assert 'db locked' in caplog.text


def test_inactivity_run_with_the_real_store_sends_this_apps_email(tmp_path):
    """cct_common's housekeeping() driving this app's reminder email: after
    ~5 idle years the reminder goes out naming every token at stake; 30 days
    later the account closes and they all expire, bought ones included."""
    from accounts_setup import make_inactivity_notify
    from cct_common.accounts import DEAD_ACCOUNT_IDLE_S, REMINDER_LEAD_S, AccountStore
    from cct_common.tokens import TokenStore

    class Clock:
        t = 1_000_000.0
        def __call__(self):
            return self.t

    clock = Clock()
    tokens = TokenStore(str(tmp_path / 'a.sqlite3'), clock=clock)
    accounts = AccountStore(tokens, signup_grant=20)
    acct = accounts.sign_in('email', 'a@example.com', 'a@example.com', email_verified=True)
    tokens.credit(acct, 40, ref='order:1')
    sent = []
    notify = make_inactivity_notify(lambda *a: sent.append(a) or (True, ''),
                                    app_name='CheapCADTools', site_url='https://example.com/p')
    clock.t += 3 * 365 * 24 * 3600                   # the old free-token rule would have fired
    accounts.housekeeping(notify)
    assert sent == [] and tokens.balance(acct) == 60
    clock.t = 1_000_000.0 + DEAD_ACCOUNT_IDLE_S - REMINDER_LEAD_S + 1
    accounts.housekeeping(notify)
    assert len(sent) == 1 and 'will be closed' in sent[0][1]
    assert 'the 60 tokens left in it will expire' in sent[0][2]
    clock.t += REMINDER_LEAD_S
    accounts.housekeeping(notify)
    assert tokens.balance(acct) == 0


# ── Postgres (DATABASE_URL, Cloud Run) ────────────────────────────────────

def test_describe_db_never_shows_a_postgres_password():
    url = 'postgresql://app:s3cret-pw@ep-x.neon.tech/cct?sslmode=require'
    assert describe_db(url) == 'Postgres ep-x.neon.tech/cct'
    assert describe_db('/data/accounts.sqlite3') == '/data/accounts.sqlite3'


def test_driver_errors_are_redacted_before_logging():
    url = 'postgresql://app:s3cret-pw@ep-x.neon.tech/cct'
    text = _redact(f'connection to {url} failed; password "s3cret-pw" rejected', url)
    assert 's3cret-pw' not in text and 'Postgres ep-x.neon.tech/cct' in text
    # a SQLite path is left alone
    assert _redact('bad file /a/b.sqlite3', '/a/b.sqlite3') == 'bad file /a/b.sqlite3'


PG = os.environ.get('CCT_TEST_POSTGRES', '').strip()


@pytest.fixture
def pg_url(monkeypatch):
    """A Postgres URL on a schema made for this test alone (skipped unless
    CCT_TEST_POSTGRES points at a server, e.g. the local cct-pg container).
    No server-use counting: its thread writes to the test's database once a
    minute for good, reopening the dropped schema (msi, 2026-11-08)."""
    if not PG:
        pytest.skip('CCT_TEST_POSTGRES not set')
    monkeypatch.setenv('CCT_SERVER_USE', '0')
    import psycopg
    from cct_common.sqlite_db import close_pool
    schema = 't_' + uuid.uuid4().hex[:12]
    with psycopg.connect(PG, autocommit=True) as conn:
        conn.execute(f'CREATE SCHEMA {schema}')
    url = f"{PG}{'&' if '?' in PG else '?'}options=-csearch_path%3D{schema}"
    try:
        yield url
    finally:
        close_pool(url)
        with psycopg.connect(PG, autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA {schema} CASCADE')


def test_database_url_keeps_the_ledger_in_postgres(tmp_path, pg_url):
    app = flask.Flask(__name__)
    sent = []
    state = init_accounts(app, log_dir=str(tmp_path), enabled=True, live=False,
                          email_sender=lambda *a: sent.append(a) or (True, ''),
                          database_url=pg_url,
                          backup_dir=str(tmp_path / 'backups'), backup_first_delay_s=0)
    assert state.healthy and state.tokens.is_postgres
    settings_for(pg_url).set('signup_grant', 7, by='test')   # the setting, in Postgres too
    assert not (tmp_path / 'accounts.sqlite3').exists()      # nothing on local disk
    assert state.backup_stop is None and not (tmp_path / 'backups').exists()
    c = app.test_client()
    c.post('/api/account/login-link', json={'email': 'a@example.com'})
    c.post('/account/login', data={'token': _token_from(sent[-1][2])})
    assert c.get('/api/account').get_json()['balance'] == 7


def test_designs_register_in_postgres(pg_url):
    from charging import DesignStore
    from cct_common.tokens import TokenStore
    TokenStore(pg_url)
    designs = DesignStore(pg_url)
    design = {'teeth': 20, 'pitch': 'GT2', 'bore': 5}
    did = designs.register('acct1', design)
    assert designs.register('acct1', dict(design)) == did      # INSERT OR IGNORE on Postgres
    assert designs.get(did) is not None and designs.get('nope') is None
    designs.purge()
    assert designs.get(did) is not None                         # fresh: kept


def test_saved_designs_in_postgres(tmp_path, pg_url):
    """My designs (cct_common 0.34.0) on the live database's engine: CCTCommon's
    own tests run the table on SQLite only (Controller, 2026-10-30)."""
    import base64
    from cct_common.saved_designs import SavedDesigns
    app = flask.Flask(__name__)
    state = init_accounts(app, log_dir=str(tmp_path), enabled=True, live=False,
                          email_sender=lambda *a: (True, ''), database_url=pg_url,
                          backup_dir=str(tmp_path / 'backups'), backup_first_delay_s=0)
    assert state.tokens.is_postgres
    acct_id = state.accounts.redeem_login_link(state.accounts.create_login_link('saved@example.com'))
    store = SavedDesigns(pg_url)
    png = 'data:image/png;base64,' + base64.b64encode(b'\x89PNG\r\n\x1a\n' + b'\0' * 32).decode()
    design = {'family': 'HTD', 'pitch': '5M', 'teeth': '20', 'dual': 'true', 'p2_teeth': '40',
              'design': '{"whole": 1}', '_ts': '123'}
    sid = store.keep(acct_id, 'pulleys', 'key1', design, name='HTD 5M 20T + 40T', thumb=png)
    assert store.keep(acct_id, 'pulleys', 'key1', dict(design, teeth='21')) == sid    # one row a design
    [row] = store.list(acct_id)
    assert row['id'] == sid and row['name'] == 'HTD 5M 20T + 40T' and row['has_thumb']
    got = store.get(acct_id, sid)
    assert got['params']['teeth'] == '21' and got['params']['p2_teeth'] == '40'
    assert 'design' not in got['params'] and '_ts' not in got['params']
    assert store.thumb(acct_id, sid)[0] == 'image/png'
    assert store.rename(acct_id, sid, 'my drive') and store.list(acct_id)[0]['name'] == 'my drive'
    store.keep(acct_id, 'pulleys', 'key1', design, name='HTD 5M 20T + 40T')
    assert store.list(acct_id)[0]['name'] == 'my drive'                               # a rename sticks
    store.seen('pulleys', '/', 'Timing Pulleys')
    store.seen('pulleys', '/tools/pulleys/', 'Timing Pulleys')                       # the upsert
    assert store.apps() == {'pulleys': {'page': '/tools/pulleys/', 'title': 'Timing Pulleys'}}
    assert store.get('someone-else', sid) is None and not store.delete('someone-else', sid)
    sid2 = store.keep(acct_id, 'gears', 'key2', {'teeth': '30'}, source='save')
    assert len(store.list(acct_id)) == 2
    assert store.delete(acct_id, sid2) and len(store.list(acct_id)) == 1
    state.accounts.delete_account(acct_id)                     # closing the account deletes its designs
    assert store.list(acct_id) == []


def test_the_live_bug_reports_table_takes_the_shared_store(pg_url):
    """cct_common 0.44.0's ReportStore on the table this app's bug_store.py made: the
    live database's bug_reports, in its old shape with a report in it, gains the
    shared columns on first use and keeps every row (the reports' admin tab reads it)."""
    import psycopg
    from cct_common.reports import COLUMNS, ReportStore
    with psycopg.connect(pg_url, autocommit=True) as conn:
        conn.execute("CREATE TABLE bug_reports (report_id TEXT PRIMARY KEY, created_at REAL NOT NULL, "
                     "report_type TEXT NOT NULL, seeing TEXT, should_see TEXT, error_msg TEXT, user_comment TEXT, "
                     "email TEXT, state TEXT, app_version TEXT, issue_url TEXT)")
        conn.execute("INSERT INTO bug_reports (report_id, created_at, report_type, seeing, state, app_version) "
                     "VALUES ('old1', 1.0, 'bug', 'from before', '{}', '2.0.30')")
    store = ReportStore(pg_url)
    store.add('new1', report_type='bug', seeing='after', should_see='', app_version='2.0.31',
              app='pulleys', account_id=None)
    with psycopg.connect(pg_url) as conn:
        cols = {r[0] for r in conn.execute("SELECT column_name FROM information_schema.columns "
                                           "WHERE table_name = 'bug_reports' AND table_schema = current_schema()")}
    assert set(COLUMNS) <= cols
    assert store.get('old1')['seeing'] == 'from before' and store.get('old1')['app'] is None
    assert store.get('new1')['app'] == 'pulleys'
    assert [r['report_id'] for r in store.list()] == ['new1', 'old1']
    ReportStore(pg_url)                                         # a second server starting: no error


# ── new accounts per IP per day ───────────────────────────────────────────

def test_signups_are_limited_per_ip(tmp_path):
    app = flask.Flask(__name__)
    app.config['TESTING'] = True
    sent = []
    init_accounts(app, log_dir=str(tmp_path), enabled=True, live=False,
                  email_sender=lambda *a: sent.append(a) or (True, ''))   # the setting: 2 a day
    c = app.test_client()
    env = {'REMOTE_ADDR': '203.0.113.7'}

    def signup(email):
        c.post('/api/account/login-link', json={'email': email}, environ_overrides=env)
        return c.post('/account/login', data={'token': _token_from(sent[-1][2])},
                      environ_overrides=env)

    assert signup('a@example.com').status_code == 303
    assert signup('b@example.com').status_code == 303
    third = signup('c@example.com')          # made, signed in, told why it has no tokens
    assert third.status_code == 200 and b'starts with none' in third.data
    assert c.get('/api/account').get_json()['balance'] == 0
    assert signup('a@example.com').status_code == 303       # existing accounts still sign in


def test_oauth_providers_follow_their_settings(tmp_path):
    app = flask.Flask(__name__)
    init_accounts(app, log_dir=str(tmp_path), enabled=True, live=False,
                  email_sender=lambda *a: (True, ''),
                  oauth_clients={'google': ('gid', 'gsecret'), 'microsoft': ('', ''),
                                 'github': ('ghid', '')})
    got = app.test_client().get('/api/account/providers').get_json()['providers']
    assert [p['id'] for p in got] == ['google']
    r = app.test_client().get('/account/oauth/google/start?next=/')
    assert r.status_code == 302 and 'accounts.google.com' in r.headers['Location']


def test_real_app_limits_two_signups_and_trusts_one_proxy_hop():
    # The per-IP limits read request.remote_addr, which ProxyFix sets from
    # the X-Forwarded-For entry the nearest PROXY_HOPS proxies appended —
    # never the visitor-controlled leading entries.
    import app as app_module
    from edge_proxy import EdgeAwareProxyFix
    assert isinstance(app_module.app.wsgi_app, EdgeAwareProxyFix)
    assert app_module.app.wsgi_app.direct.x_for == int(os.environ.get('PROXY_HOPS', '1'))
    assert app_module.app.wsgi_app.direct.x_host == 0          # see tests/test_edge_proxy.py


# ── buying tokens ─────────────────────────────────────────────────────────

def test_buy_page_offers_only_providers_with_keys(tmp_path):
    from cct_common.payments import DEFAULT_PACKS, PayPalConfig, StripeConfig
    app = flask.Flask(__name__)
    state = init_accounts(app, log_dir=str(tmp_path), enabled=True, live=False,
                          email_sender=lambda *a: (True, ''),
                          payments={'packs': DEFAULT_PACKS,
                                    'paypal': PayPalConfig('pp-id', 'pp-secret'),
                                    'stripe': StripeConfig('')})
    assert state.payment_providers == ['paypal']
    c = app.test_client()
    assert c.get('/account/buy').status_code == 200
    assert c.post('/api/payments/paypal/orders', json={'pack': 'paypal-200'}).status_code == 401
    assert c.post('/api/payments/stripe/checkout', json={}).status_code == 404


def test_real_app_buy_url_is_the_setting():
    # The buy dialog's link is the buy_url business setting (cct_common.settings),
    # the site's shared buy page (this app's own /account/buy on cheapcadtools.com);
    # the app attaches none of its own.
    from charging import charges
    import app  # noqa: F401 (attaches charges)
    assert charges._buy_url is None


def test_account_info_offers_the_buy_page_once_a_provider_is_set(tmp_path):
    # The balance dialog's Buy button comes from /api/account's buy_url,
    # which charges.attach() fills in.
    from cct_common.payments import DEFAULT_PACKS, PayPalConfig, StripeConfig
    from charging import Charges
    app = flask.Flask(__name__)
    app.config['TESTING'] = True
    sent = []
    state = init_accounts(app, log_dir=str(tmp_path), enabled=True, live=False,
                          email_sender=lambda *a: sent.append(a) or (True, ''),
                          payments={'packs': DEFAULT_PACKS, 'paypal': PayPalConfig('id', 'secret'),
                                    'stripe': StripeConfig('')})
    Charges().attach(app, state, buy_url='/account/buy')
    c = app.test_client()
    c.post('/api/account/login-link', json={'email': 'a@example.com'})
    c.post('/account/login', data={'token': _token_from(sent[-1][2])})
    info = c.get('/api/account').get_json()
    assert info['buy_url'] == '/account/buy'
    assert info['free'] == 10 and info['purchased'] == 0   # the built-in grant (0.98.0) and 'free_expires' not in info
    assert info['account_expires'] > info['last_sign_in']
