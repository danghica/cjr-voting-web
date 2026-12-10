"""Bounded native CJR-extracted sequential IRV, with canonical ballot order."""
import os
from pathlib import Path
import subprocess

RUNNER = Path(os.environ.get('VOTING_RUNNER', str(Path(__file__).resolve().parents[1] / 'build/ranked-choice')))
MAX_OPTIONS = 20
MAX_BALLOTS = 10000


def count_choices(n: int, ballots: list[list[int]], limit: int) -> list[int]:
    if type(n) is not int or type(limit) is not int or not 0 <= limit <= n <= MAX_OPTIONS or len(ballots) > MAX_BALLOTS:
        raise ValueError('Election exceeds supported limits')
    for row in ballots:
        if len(row) > n or len(row) != len(set(row)) or any(type(c) is not int or not 0 <= c < n for c in row):
            raise ValueError('Invalid ranking')
    ordered = sorted(ballots)
    width = max(map(len, ordered), default=0)
    cells = [str(c) for row in ordered for c in row + [-1] * (width - len(row))]
    payload = f'{n} {len(ordered)} {width} {limit}\n' + ' '.join(cells) + '\n'
    result = subprocess.run([str(RUNNER)], input=payload, text=True, capture_output=True, timeout=10, check=True)
    choices = [int(c) for c in result.stdout.split()]
    if len(choices) > limit or len(choices) != len(set(choices)) or any(not 0 <= c < n for c in choices):
        raise RuntimeError('Invalid native result')
    # Check each returned position against the residual profile as a defense at
    # the web/native boundary, matching the CJR runtime guard's convention.
    accepted = []
    remaining = ordered
    for winner in choices:
        if not any(remaining) or any(
            all(other in row and row.index(other) < (row.index(winner) if winner in row else len(row))
                for row in remaining) for other in range(n)
        ):
            break
        accepted.append(winner)
        remaining = [[c for c in row if c != winner] for row in remaining]
    return accepted


def count(n: int, ballots: list[list[int]]) -> int:
    """Compatibility interface for existing single-choice integrations."""
    choices = count_choices(n, ballots, 1 if n else 0)
    return choices[0] if choices else -1
