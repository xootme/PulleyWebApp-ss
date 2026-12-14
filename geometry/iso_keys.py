"""ISO 773 parallel keys: the keyway a bore takes, as the page's ISO Key button sizes it
(templates/index.html applyISO773Default; tests/test_iso_keys.py keeps the two tables equal).
M9 (a) of UXReview's 2026-12-12 review, the owner's "ux pulley rec": agents ask for it with
hub_keyway "iso" instead of looking ISO 773 up themselves."""
import math

# (largest bore, key width W, hub depth t2, corner radius r), mm
TABLE = (
    (6, 2, 1.0, 0.16),
    (8, 2, 1.0, 0.16),
    (10, 3, 1.4, 0.16),
    (12, 4, 1.8, 0.16),
    (17, 5, 2.3, 0.25),
    (22, 6, 2.8, 0.25),
    (30, 8, 3.3, 0.25),
    (38, 10, 3.3, 0.25),
    (44, 12, 3.3, 0.40),
    (50, 14, 3.8, 0.40),
    (58, 16, 4.3, 0.40),
    (65, 18, 4.4, 0.40),
    (75, 20, 4.9, 0.40),
    (85, 22, 5.4, 0.60),
    (95, 25, 5.4, 0.60),
    (110, 28, 6.4, 0.60),
    (130, 32, 7.4, 0.60),
)


def keyway(bore_mm: float) -> tuple:
    """(width, depth) of the keyway for a bore: the first row whose largest bore holds it (the
    last row past 130 mm), its depth t2 + r (the key's corner clears), to 0.1 mm as the page
    rounds it (half up)."""
    row = next((r for r in TABLE if bore_mm <= r[0]), TABLE[-1])
    _, w, t2, r = row
    return float(w), math.floor((t2 + r) * 10 + 0.5) / 10
