"""M2 and M3 of UXReview's 2026-12-12 review, the owner's "ux pulley rec": every card's ▼ is a
real button, named for its card, that says whether the card is open (its aria-expanded follows
the arrow's 'open' class, which every toggle sets); the Hub, Spokes and Flanges checkboxes are
named; the 3D Mode switch is a named switch; in 2D, a line under Download says where STEP is.
tests/browser/bore_ui.js drives them with the keyboard."""
import re

import pytest


@pytest.fixture
def page(client, monkeypatch):
    monkeypatch.setenv('QUEUE_DISABLED', '1')
    return client.get('/').get_data(as_text=True)


def test_every_arrow_is_a_named_button_with_its_state(page):
    assert not re.search(r'<span class="hub-arrow', page)
    arrows = re.findall(r'<button type="button" class="hub-arrow( open)?" id="([^"]+)" '
                        r'aria-expanded="(true|false)" aria-label="([^"]+)">', page)
    assert len(arrows) == 13                     # 11 cards, and the Spline card once per pulley
    for is_open, ident, expanded, name in arrows:
        assert expanded == ('true' if is_open else 'false'), ident
        assert name.endswith(' settings'), ident
    names = {name for *_, name in arrows}
    assert names == {'Belt Profile settings', 'Size settings', 'Advanced settings', 'Hub settings',
                     'Spokes settings', 'Flanges settings', 'Spline settings'}
    # the state follows every toggle
    assert "_arrowWatch.observe(a, { attributes: true, attributeFilter: ['class'] });" in page


def test_the_header_checkboxes_and_the_3d_switch_are_named(page):
    for ident, name in (('hub1_enabled', 'Hub'), ('hub2_enabled', 'Hub'), ('spokes1_enabled', 'Spokes'),
                        ('spokes2_enabled', 'Spokes'), ('flange1_enabled', 'Flanges'),
                        ('flange2_enabled', 'Flanges')):
        assert f'<input type="checkbox" id="{ident}" aria-label="{name}"' in page, ident
    assert '<input type="checkbox" id="feature_build" role="switch" aria-label="3D mode"' in page


def test_2d_says_where_step_is(page):
    assert ('<div class="hub-info fb-2d" id="step-in-3d">STEP files, hubs, flanges and belt width are in '
            '3D Mode (the switch at the top left).</div>') in page
