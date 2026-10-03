#!/usr/bin/env python3
"""apply_speaker_map.py <in.txt> <map.txt> [> out.txt]

Applies the identify_speakers LLM output to a session transcript.
map.txt lines look like:
    SPEAKER_00=SUBJECT
    SPEAKER_01=PHOTOGRAPHER
    NAMES: SPEAKER_00->Tammy, SPEAKER_01->photographer
Unknown/garbled lines are ignored; unmapped SPEAKER_NN labels are left
as-is (safer than guessing). Substitution is whole-word at line-start
label position, so evidence text mentioning 'speaker 1' is untouched.
"""
import re
import sys


def main() -> None:
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    txt = open(sys.argv[1], encoding="utf-8").read()
    mapping = {}
    for line in open(sys.argv[2], encoding="utf-8"):
        line = line.strip()
        m = re.match(r"^(SPEAKER_\d+)\s*=\s*([A-Z][A-Z0-9_]*)$", line)
        if m:
            mapping[m.group(1)] = m.group(2)
    if not mapping:
        print("warning: no valid mappings found; output unchanged",
              file=sys.stderr)
    for k, v in mapping.items():
        txt = re.sub(rf"(?m)^{re.escape(k)}\b", v, txt)
    print(txt, end="")


if __name__ == "__main__":
    main()
