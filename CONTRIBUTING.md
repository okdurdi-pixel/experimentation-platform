# Contributing to Variant

## Setup

No dependencies beyond Python 3.10+. Clone, then:

```bash
python3 -m unittest discover -s tests -v
python3 demo.py
```

## Ground rules

- Standard library only in the core package. If a change seems to need a
  dependency, open an issue explaining why first.
- New behaviour needs a test. Correctness properties (invariants that must
  hold for all inputs) need a randomised/property test, not only examples.
- Keep public APIs deterministic: pass clocks and seeds in; do not read the
  wall clock or global RNG inside core logic.
- Run `ruff check .` before submitting (configuration in `pyproject.toml`).
- Update `CHANGELOG.md` under Unreleased and the relevant docs in `docs/`.

## Pull requests

Small, focused PRs with a description of the problem, the change, and the
test evidence. Behaviour changes that alter documented semantics must update
`docs/DECISIONS.md` with the reasoning.
