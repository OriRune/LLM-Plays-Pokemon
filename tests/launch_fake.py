"""A stand-in for ``python -m harness`` that plays the corridor game with a scripted model (WP8.40's launcher tests).

``python -m tests.launch_fake run CONFIG ...`` takes the same arguments as ``python -m harness run`` and goes through
the same ``harness.__main__.main``; only the game and the model are the tests' fakes. Checkpoints are real files, so a
run can be resumed from one in another process.
"""
from __future__ import annotations

import sys

from harness.__main__ import main
from tests.test_loop import ScriptedModel, reply
from tests.test_runner import FileGame


def run(argv: list[str]) -> int:
    return main(argv, adapter_factory=lambda config: FileGame(5),
                model_factory=lambda model_config: ScriptedModel([reply([{"button": "RIGHT"}])]))


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
