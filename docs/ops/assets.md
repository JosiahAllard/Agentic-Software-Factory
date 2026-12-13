# Asset lessons

This repository's keyword lines for asset and art sessions: the creative library's fall-back
(knowledge/asset-generation/LIBRARY.md "Lessons"), since this repository's `.kit.json` has no
`guard.data_roots` entry for the library. One line per session, failures included, in the form of
knowledge/asset-generation/README.md rule 5:

`date | command | model | what for | result | lesson`

A critique session's lesson says, per axis, how often the critics moved the measured band, and
whether each gap judged closed moved its number. Copy these lines into the library's
`lessons/<category>/` when this repository gets the data root.

## Lines

- 2026-12-13 | comfy_gen.py edit of step0_ink (seed 20261213), a scripted 32 px re-pad up, art_score.py --sheet --framing centred | Qwen-Image-Edit 2511 (fp8) + Lightning 4-step LoRA | critique round 1 of the hand-held lantern prop (Step 0 pick: ink line art, flat fills): wooden grip on the bail, glass highlights toward #8fb3c9, centroid up | ITERATE, mean 2.8; centroid_offset 0.0897 to 0.0362, components 1 to 2 (the grip its own blob: shape ceiling 4 to 3), off_palette_share 0.0156 to 0.0268 (the streaks came out saturated cyan); a first edit with the hex code in its prompt turned the flame blue-white and was dropped | value: the critic scored 2 on the cyan streaks, which no banded number reads (value is looked); each gap judged closed moved its number; never put a hex code in an edit prompt: name the colour in words, or recolour in code
- 2026-12-13 | comfy_gen.py edit of round1_ink (seed 20261213) to thicken the bail into a rod, a scripted globe recolour and 1.02 scale with a 22 px move down, art_score.py --sheet --framing centred | Qwen-Image-Edit 2511 (fp8) + Lightning 4-step LoRA | critique round 2: streaks to a light tone of #8fb3c9 under the glow, the pale pane fill back, framing by scale not row moves, the bail joined to the grip | PASS, mean 3.4 (palette 4, lighting 3, shape 3, materials 3, composition 4); off_palette_share 0.0143, pane-near share 0.0927, fg_share 0.2434, centroid_offset 0.0383, components 1 | palette: the critic kept the measured band 4; composition: kept the ceiling 4; shape: the critic went one under its ceiling 4 (the edit squared the bail's arch); each of the four gaps judged closed moved its number; colour fixes in code met every done-when number where the prompt edit had missed
