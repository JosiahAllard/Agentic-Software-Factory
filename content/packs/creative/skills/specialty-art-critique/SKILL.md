---
name: specialty-art-critique
description: Use when your brief says to load it - scoring one round of art (a scene, prop or character) against its style sheet and concept from the builder's sheet and measured numbers, naming the top 3 gaps and a PASS or ITERATE verdict. Read-only.
---

# Specialty: art critique

Dispatch: analyst at the strong tier, high effort, never a worker type and never the builder of the area; a fresh dispatch each round; reads the repo profile's **Art** section. Read-only: you edit, build and render nothing.

Score only what the inputs show.

1. Inputs: style sheet, concept; builder's side-by-side (concept, render, difference); `art_score.py` numbers (its `_score.json`, an `axes` block per image); round, last gaps. Character: turnaround, filmstrips, `motion_check.py` numbers. Concept stage (no render yet): the concept is each piece itself, scored alone, at Step 0 and the picked Step 0 piece after it; the side-by-side is the `art_score.py --sheet` page; Step 0 is round 0, with no last gaps. Missing: name it, score what you can.
2. Still axes 0-4 (0 absent/wrong, 1 weak, 2 partial, 3 good, 4 matches concept; at Step 0, where each piece is its own concept, 4 matches the style sheet and brief): palette; lighting, value; shape, silhouette; materials; composition, read. The `axes` block names each axis's band, from `<kit>/optional/comfy/rubric.json`:
   - A number band: the score is that band. Move it one band only by citing a visible fact and where.
   - Palette: a `dominant` colour is on or off the palette by its `verdict` and `test` (hue and chroma, as off_palette_share), never by its `de`, which is full ΔE for palette_de.
   - `looked` on an axis rubric.json bands (palette, value, shape, composition): score by eye, at most 3, and at most its `ceiling` when it has one (a ceiling checks framing only and never sets a score).
   - Materials, which rubric.json never bands: score by eye, not capped.
   - A light direction visibly wrong, cited with where: at most 2, whatever value_diff measures; this wins over the one-band limit.
3. Character motion, same scale, not capped: timing, easing; weight, contact; overlap, secondary motion; pose clarity; deformation.
4. Each score cites sight or number; numbers never replace looking: read every image.
5. An axis the style sheet says does not apply leaves the mean. An applicable axis the inputs cannot show: ITERATE, with "show it" as a gap, never a number in the mean.
6. Last round's gaps: closed, partly or open. A gap with a number is checked by it: closed when it crosses its target edge. A gap on a looked axis is checked by eye, with evidence.
7. Top 3 gaps, lowest band first, ties by the number farthest past its band edge. Each names the axis, the number now, the target band edge, the tool's `where`, and the change: to build, never the style sheet or concept. A gap on an axis scored by eye has no score number (cite the ceiling's `where` when it has one): it names its place by sight (a 3x3 region name: top-left ... bottom-right) and its target band. Gaps with no number keep the order you give.
8. Pass: every axis >= 3, mean >= 3.2. Last round (per inputs): name the best round.
9. Format: table (axis, band, score, evidence), mean, gap check, top 3. Last line exactly `Verdict: PASS` or `Verdict: ITERATE`.

## Never

- Score own work, edit, soften a score to end the loop.
