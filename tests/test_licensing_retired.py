"""The old add-ins' licensing routes are gone (the owner, 2026-12-01, "licensing a").

cct_common.licensing registered /api/provision, /api/desktop/*, /api/admin/licences,
/api/autodesk-ipn, /api/woo-webhook and /api/subscribers/* for the old Fusion and FreeCAD
add-ins. On Cloud Run they granted nothing, but /api/autodesk-ipn took unauthenticated posts and
mailed a "subscription is active" welcome to any address. The add-ins are being rebuilt from
scratch (CCT_Addins) with endpoints of their own, so none of these may answer here."""
import pytest

RETIRED = [
    ('POST', '/api/provision'),
    ('POST', '/api/desktop/licence-import'),
    ('POST', '/api/desktop/licence-import-wc'),
    ('POST', '/api/desktop/activate'),
    ('POST', '/api/desktop/verify'),
    ('GET', '/api/admin/licences'),
    ('POST', '/api/admin/licences/ABC/resend-email'),
    ('POST', '/api/admin/licences/ABC/reset'),
    ('POST', '/api/autodesk-ipn'),
    ('POST', '/api/woo-webhook'),
    ('POST', '/api/subscribers/add'),
    ('POST', '/api/subscribers/remove'),
    ('OPTIONS', '/api/subscribers/add'),
]


@pytest.mark.parametrize('method, path', RETIRED, ids=[f'{m} {p}' for m, p in RETIRED])
def test_the_old_licensing_routes_answer_404(client, method, path):
    r = client.open(path, method=method, json={'user_id': 'u', 'email': 'someone@example.com',
                                               'backdoor_key': 'xoot', 'licence_key': 'ABC',
                                               'machine_id': 'm'})
    assert r.status_code == 404, (path, r.status_code, r.data[:200])
    assert 'Access-Control-Allow-Origin' not in r.headers


def test_an_ipn_post_mails_no_one(client, monkeypatch):
    import app as A
    sent = []
    monkeypatch.setattr(A, '_smtp_send', lambda *a, **k: (sent.append(a), (True, ''))[1])
    r = client.post('/api/autodesk-ipn', data={'payment_status': 'Completed', 'txn_id': 't1',
                                               'buyer_adsk_account': 'someone@example.com'})
    assert r.status_code == 404 and sent == []


def test_no_route_of_the_app_is_a_licensing_one():
    import app as A
    rules = [r.rule for r in A.app.url_map.iter_rules()]
    gone = ('/api/provision', '/api/desktop/', '/api/admin/licences', '/api/autodesk-ipn',
            '/api/woo-webhook', '/api/subscribers/')
    assert not [r for r in rules if r.startswith(gone)]
