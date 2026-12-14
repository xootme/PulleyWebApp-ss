"""A 3D preview that can't be built because the bore is past the tooth root refuses in the check's
own words, not the mesh library's "Vertices must be (n,2)" (the owner's "pulley impossible a",
2026-12-13; found in roundtrip_ui's kept server logs: a spline 23/26 on HTD 3M 20T)."""

SPLINE_PAST_ROOT = (
    "family=HTD&pitch=3M&teeth=20&bore=23.0105&print_extra=0&clearance_preset=STANDARD&clearance_custom=0"
    "&backlash_preset=STANDARD&backlash_custom=0&bore_shape=spline&spline_type=straight&spline_n=6"
    "&spline_minor=23&spline_major=26&spline_width=6&spline_ring_top=0&spline_ring_bottom=1&spline_cb_bottom=0"
    "&spline_washer=1&spokes_enabled=1&spokes_hub_od=24&spokes_rim_depth=2&spokes_width=4&spokes_fillet_tip=1"
    "&spokes_fillet_base=1.5&spokes_count=4&spokes_height=0&flange_enabled=1&flange_3dprint=0&flange_angle=15"
    "&flange_rim_radius=3&flange_height=1.5&flange_plate_height=1.0&flange_bend_radius=0&flange_top_separate=1"
    "&hub_height_for_flange=10&clearance_height=2&sv=1&belt_height=10")


def test_a_bore_past_the_root_refuses_in_the_checks_words(client):
    warned = [w for w in client.get('/api/dimensions?' + SPLINE_PAST_ROOT + '&feature_build=1').get_json()['warnings']
              if 'root' in w]
    assert warned
    for part in ('', '&part=spline'):
        r = client.get('/api/preview-stl?' + SPLINE_PAST_ROOT + part)
        assert r.status_code == 400
        assert r.get_json() == {'error': ' '.join(warned)}
        assert 'Vertices' not in r.get_data(as_text=True)


def test_a_design_that_builds_still_previews(client):
    r = client.get('/api/preview-stl?family=HTD&pitch=3M&teeth=20&bore=5&belt_height=10')
    assert r.status_code == 200 and r.mimetype == 'model/stl'
