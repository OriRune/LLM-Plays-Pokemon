# Fixtures for WP7.19 (stops that hold, the door count with both ends)

Copied unchanged from the checkpoints of the Gemma 4 12B run of Nov 29, 2026, 23:13
(`runs/20261129-231317_gemma-4-12b-it-qat-q4_0_resume_full/trial_1/checkpoints/`), turns 201 to 500,
which spent 190 turns inside Viridian City after the parcel. The old man's "I absolutely forbid you
from going through here!" at (22,11) stopped its walks north on turns 368, 418 and 424.

- `viridian_turn450.state` and `viridian_turn450.state.adapter.json`: `turn_000450.state` and its
  adapter sidecar. Viridian City at (36,20), below the Mart door (used 16 times), the parcel in the
  bag. The memory holds the stop at (22,11) from act 423 in the form saved before WP7.19 (no
  `stop_info`); the tests drop it and let the old man stop the player twice.

Used by `tests/test_stops.py`.
