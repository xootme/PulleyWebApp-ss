# Changelog

What changes for people using the Timing Pulley Generator, newest first. The
version is the one the nightly release gives it (tools/release.py); until then
an entry sits under "Unreleased".

## Unreleased

- **Belt grooves have the standards' true shape.** The grooves for HTD, RPP,
  STD and inch (MXL to XXH) belts came out too narrow, most on pulleys with
  few teeth: by 0.45 mm on an HTD 5M pulley with 12 teeth. They now match ISO
  13050 and ISO 5294 (STD 2M, 3M and 5M, which the standard leaves out, are
  drawn the same way), so belts sit more freely. GT 5M grooves are wider too,
  and 0.15 mm deeper, for the belt's full tooth. **These files come out
  different if downloaded again.** If you print one pulley to match one you
  already have, print both again.
- **3D Print Compensation: less for small teeth.** With wider grooves the
  pulley's teeth are narrower, so they take less: 0.29 mm on an HTD 5M pulley
  with 12 teeth, where it was 0.40. A design saved with more is made at the
  new limit, and says so; downloading one you paid for is still free.
- **Print supports hold the whole flange.** Under a top flange printed in
  place, the support ribs left a wider gap at their inner end than the Air Gap
  says: 0.47 mm for 0.2 at a 15° flange. The gap is now the same all along.
- **RPP 20M belts are drawn right.** The belt's tooth came out much too
  narrow, from a misprint in the standard. Pulleys are not affected.
- **Downloads no longer hang.** Some downloads waited about a minute and then
  failed with an error: a server worker could start unable to take one. Each
  worker now starts ready (cct_common 0.26.0).
- **Metal flange STEP files download again.** The STEP download of a metal
  (not 3D-printed) flange failed with an error every time; it now gives the
  file.
- **A field left empty takes its default.** Clearing a number field, such as
  the belt height, the teeth or the print extra, made the 3D preview, the
  Dimensions check and every download fail with an error. An empty field now
  counts as its default, as if it hadn't been sent.
- **Keyed and D-flat bores in STEP files.** A pulley with a keyway or D-flat
  but no hub got a STEP file with a plain round bore; it now has the key or
  flat, as its STL always did. And a hub with two captured-nut set screws on a
  keyway or flat (where only one screw is made) no longer gets a second,
  empty bulge on its STL and 3D view. **These files come out different if
  downloaded again.**
- **No warning about a value already typed over.** Typing "45" on a busy
  server could show 4's warning once 45's answer took over 2 s. A warning or
  spoke panel now shows only for the value still in the field. Typing
  somewhere that asks nothing new, such as the bug-report box, no longer
  throws away a warning that was waiting; it shows 2 s after the last key.
- **A new design no longer opens with a face-width warning.** Since 2026-10-08
  the 2D view, where a new design opens, left the clearance height
  at 0.5 mm, so the face was too narrow and the Dimensions panel warned of it.
  The clearance height again makes the face the standard's minimum in 2D as in
  3D, except on a flanged design (the 2D view leaves flanges out), whose
  clearance stays the 3D one.
- **"Drawing the pulley…" over the preview.** While the picture or the 3D
  model is redrawn, a large card covers the preview (it was a small "Loading
  3D…" in the footer). Auto-fix and the spoke card's Auto-fit now close their
  warning at once, the card showing until the new part is drawn. A warning no
  longer appears while a value is still being typed: it waits until 2 s after
  the last keystroke, or until Enter, Tab or leaving the field.
- **Imperial belts (MXL, XL, L, H, XH, XXH) have the right thickness.** Belt
  files (SVG, DXF, STEP, STL) and the drive animation drew these belts too
  thick: they now use ISO 5296-1's overall belt height (MXL 1.14, XL 2.3,
  L 3.6, H 4.3, XH 11.2, XXH 15.7 mm; they were 1.65, 3.84, 6.48, 8.64, 17.53,
  25.41). **A belt file downloaded again comes out thinner than before.**
  Pulleys, belt lengths, tooth counts and centre distances are unchanged.
- **Agents: `belt_teeth`.** The v1 API takes a two-pulley drive's belt tooth
  count and returns the centre distance it gives (check's `drive.centre`).
