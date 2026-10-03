# mt — model/skills catalog tooling (machine-translation)

Moved here from `~/mt/` on 2026-09-20 into the project area. This is the
tooling used to build, curate, split, de-duplicate, and translate the model /
skills catalogs.

## What each script does
- `build_catalog_txt.py` — build a flat text catalog from source data
- `curate_available.py` — filter/curate the "available" catalog (e.g. `grep '| nvidia |'` for one vendor tap)
- `split_catalog.py` — split a catalog into parts (e.g. english / non-english)
- `tag_dupes.py` — find/tag duplicate entries
- `translate_catalog.py` / `translate_google.py` — translate catalog entries using Argos Translate (neural MT)
- `install_cyrillic.py` — install a Cyrillic font (needed to render translated Cyrillic output)

## How it was used
Built 2026-09-14 to process the skills catalogs (the `data/llm/skills_catalog*`
files): produce the `skills_catalog_available_nonenglish.txt` and
`skills_catalog_openclaw_nonenglish.txt` outputs by splitting then translating
the catalog via Argos Translate.

## The venv (`mtvenv/`, 5.9G)
A Python 3.14 virtualenv carrying the **Argos Translate** neural-MT stack.
The large size is because Argos bundles a full PyTorch + CUDA 13 + cuDNN +
Triton runtime (`lib/python3.14/site-packages/nvidia`, `torch`, `triton`).
That's expected, not bloat.

Run the scripts with `./mtvenv/bin/python <script>.py`.

## Notes
- Uses Argos Translate (`argostranslate` + `ctranslate2`). Needs GPU/CUDA for
  translate_catalog; `--google` variant uses the Google web endpoint instead.
- Tied to the skills-catalog translation work in `data/llm/`.
