"""Machining metals: what a machined part is made of, for the CCT apps that
count its stiffness and mass (Cycloidal's "Machined" disc first: its contact
stress takes the metal's modulus, its mass solid volume × density). One
table, like `filaments`, so the apps' menus and numbers can't drift apart.

    from cct_common import metals

    metals.metal("al_6061_t6").modulus      # 68300.0 MPa
    metals.metal("steel_4140").density      # 7.80 g/cm³
    metals.metal("steel_4140").contact_stress   # 710.6 MPa (AGMA grade 1, 230 HB)

The four are the owner's (in Cycloidal's tab, 2026-12-10: "For machined
parts, add aluminum and steel alloys to the materials list", "6061-T6
aluminium, 7075-T6 aluminium, 1045 carbon steel, 4140 alloy steel"), and so
are their labels. Every figure is a producer's datasheet value (MFR), with
the sheet, its revision and the page in its source; read 2026-12-10. A
figure a sheet doesn't give is None, never an estimate: Kaiser's aluminium
sheets give no Poisson's ratio.

**modulus**: Young's modulus, MPa (N/mm²). **density**: g/cm³, the solid
metal's; a solid part's mass in grams is its volume in mm³ × density /
1000. **poisson**: Poisson's ratio, or None.

**condition** names the temper or heat treatment the part is machined in,
for information: modulus, density and Poisson's ratio move by about 1 %
with it, and the sheets give one typical value for every condition. Strength
(yield, tensile, fatigue), which does depend on it, is not in this table,
nor is friction, except the allowable contact stress below.

**contact_stress**: the allowable (permissible) contact stress, MPa, or None
(the owner in Controller's tab, 2026-12-11: "contact stress go", for
Cycloidal's machined disc, whose peak Hertz stress had no limit to meet). No
maker's sheet gives one, so it is a standard's (basis STD): ANSI/AGMA
2001-D04 and 2101-D04's allowable contact stress number for through-hardened
steel, grade 1, Sc = 2.22 HB + 200 MPa, at 10^7 cycles and 0.99 reliability
(read in Shigley's Mechanical Engineering Design, 10th ed., Fig. 14-5). HB is
the hardness of the condition recorded, from Ovako's sheet: 4140 +QT at 230
HB, the minimum of variant 326C (25-180 mm bar); 1045 at 190 HB, Ovako's
typical for C45 +N (it gives no minimum for +N or +AR). Life, size,
reliability and the other rating factors are the app's to apply. AGMA gives
no figure for aluminium, nor does Kaiser, so the aluminium is None.

Aluminium: Kaiser Aluminum's Rod & Bar technical data sheets (no revision
date printed on them), the T6, T651 rows. Steel: Ovako's Material Data
Sheets, "Other properties (typical values)". 4140's is Ovako's 42CrMo4
sheet, whose variants 6115 ("conform with SAE 4140") and 326C ("fulfils SAE
4140") are 4140; 1045's is Ovako's C45 sheet, which lists AISI/SAE 1045
among its similar designations.
"""
from __future__ import annotations

from dataclasses import dataclass

MFR, EST, STD = "MFR", "EST", "STD"

_READ = "read 2026-12-10"
_READ_CONTACT = "read 2026-12-11"
_K6061 = "Kaiser Aluminum Rod & Bar Alloy 6061 Technical Data (no revision date printed)"
_K7075 = "Kaiser Aluminum Rod & Bar Alloy 7075 Technical Data (no revision date printed)"
_O4140 = ("Ovako 42CrMo4 Material Data Sheet (variants 6115 and 326C to SAE 4140), "
          "last revised 2026-11-02, p. 7, other properties (typical values)")
_O1045 = ("Ovako C45 Material Data Sheet (lists AISI/SAE 1045 as a similar designation), "
          "last revised 2025-01-30, p. 6, other properties (typical values)")
_AGMA = ("ANSI/AGMA 2001-D04 and 2101-D04, allowable contact stress number for "
         "through-hardened steel, grade 1: Sc = 2.22 HB + 200 MPa, at 10^7 cycles and "
         "0.99 reliability (as reproduced in Budynas & Nisbett, Shigley's Mechanical "
         "Engineering Design, 10th ed., Fig. 14-5, p. 743)")


@dataclass(frozen=True)
class Metal:
    key: str
    label: str
    condition: str
    density: float              # g/cm³
    density_source: str
    modulus: float              # MPa (N/mm²), Young's
    modulus_source: str
    poisson: float | None = None
    poisson_source: str = ""
    density_basis: str = MFR
    modulus_basis: str = MFR
    poisson_basis: str = MFR
    contact_stress: float | None = None     # MPa, allowable (permissible)
    contact_stress_source: str = ""
    contact_stress_basis: str = ""


METALS = {m.key: m for m in (
    Metal("al_6061_t6", "6061-T6 aluminium", "T6",
          2.70, f"{_K6061}, p. 2, nominal density (20 °C) 2.70 Mg/m³, {_READ}",
          68300.0, f"{_K6061}, p. 1, T6, T651 modulus of elasticity 68.3 GPa (10.0 ksi × 10³), {_READ}",
          poisson_basis=""),
    Metal("al_7075_t6", "7075-T6 aluminium", "T6",
          2.80, f"{_K7075}, p. 2, nominal density (20 °C) 2.80 Mg/m³, {_READ}",
          71000.0, f"{_K7075}, p. 1, T6, T651 modulus of elasticity 71.0 GPa (10.3 ksi × 10³), {_READ}",
          poisson_basis=""),
    Metal("steel_1045", "1045 carbon steel", "as rolled (+AR) or normalized (+N)",
          7.80, f"{_O1045}: density 7800 kg/m³, {_READ}",
          210000.0, f"{_O1045}: Young's modulus 210 GPa, {_READ}",
          0.3, f"{_O1045}: Poisson's ratio 0.3, {_READ}",
          contact_stress=621.8,
          contact_stress_source=(
              f"{_AGMA}; at 190 HB, Ovako C45 Material Data Sheet, last revised 2025-01-30, "
              "p. 2, mechanical properties, variant 047A +N round bar: 190 HB typical "
              "(Ovako gives no minimum for +N, and +AR only < 230 HB): "
              f"2.22 × 190 + 200 = 621.8 MPa, {_READ_CONTACT}"),
          contact_stress_basis=STD),
    Metal("steel_4140", "4140 alloy steel", "quenched and tempered (+QT)",
          7.80, f"{_O4140}: density 7800 kg/m³, {_READ}",
          210000.0, f"{_O4140}: Young's modulus 210 GPa, {_READ}",
          0.3, f"{_O4140}: Poisson's ratio 0.3, {_READ}",
          contact_stress=710.6,
          contact_stress_source=(
              f"{_AGMA}; at 230 HB, Ovako 42CrMo4 Material Data Sheet, last revised "
              "2026-11-02, p. 3, mechanical properties, variant 326C +QT round bar "
              "25 < 180 mm: 230-330 HB, its minimum (variant 6115 +QT, 25 < 60 mm "
              f"only, is 316-375 HB): 2.22 × 230 + 200 = 710.6 MPa, {_READ_CONTACT}"),
          contact_stress_basis=STD),
)}


def metal(key: str) -> Metal:
    try:
        return METALS[key]
    except KeyError:
        raise ValueError(f"unknown metal {key!r}: choose one of {', '.join(METALS)}") from None


def options() -> list:
    """The metals, for the apps' menus."""
    return [{"key": m.key, "label": m.label} for m in METALS.values()]
