"""Freeze the RL / feature vocabularies and column layouts in ``data/game/rl_vocab.json``.

Names and columns are append-only: what the file holds keeps its place, anything new in the
catalog or the code goes at the end of the current obs version's columns. Run after the run
catalog or a layout changed:

    python scripts/update_rl_vocab.py            # append what is new
    python scripts/update_rl_vocab.py --check    # exit 1 if something is missing

Once shards or checkpoints of an obs version exist, bump ``rl.obs.OBS_VERSION`` (and the
``LEGACY_*`` widths) before appending more columns.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
PATH = ROOT / "data" / "game" / "rl_vocab.json"


def current() -> dict:
    """The file's content with every new name and column appended."""
    from cursed_words_solver.rl import actions, obs
    from cursed_words_solver.sim.game import features as F

    old = F.frozen_vocab()
    layouts = {v: {k: list(c) for k, c in d.items()} for v, d in old["layouts"].items()}
    mine = layouts.setdefault(str(obs.OBS_VERSION), {})
    for kind, cols in (("token", obs.token_columns()), ("global", obs.global_columns()),
                       ("action", actions.action_columns()), ("classes", obs.class_vocab()),
                       ("features", F.feature_names())):
        frozen = sum(len(d.get(kind, ())) for d in layouts.values())
        mine.setdefault(kind, []).extend(list(cols)[frozen:])
    return {"_meta": {"about": "append-only RL vocabularies and columns; see scripts/update_rl_vocab.py"},
            "names": F._vocab(), "layouts": layouts}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    text = json.dumps(current(), ensure_ascii=False, indent=1) + "\n"
    if args.check:
        ok = PATH.read_text(encoding="utf-8") == text
        print("rl_vocab.json is up to date" if ok else "rl_vocab.json misses names or columns")
        return 0 if ok else 1
    PATH.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {PATH.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
