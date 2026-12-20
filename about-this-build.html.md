# About this build

This documentation was built on **2026-12-20 14:59 UTC** from commit 0efdedc on branch main, for **hatchway 0.0.96** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.96) is behind the latest release on PyPI (0.0.97): `pip install hatchway` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 0efdedc6b2f4f08454b1c2dcdc840446b487d355 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/hatchway       |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/hatchway                                                               |
| Run          | 50640467315                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 0efdedc6b2f4f08454b1c2dcdc840446b487d355 (in the history of the built commit) |

## Tools

|          |         |
|----------|---------|
| epythet  | 0.2.26  |
| Sphinx   | 9.1.1   |
| docutils | 0.22.4  |
| Python   | 3.12.16 |

## Configuration as resolved

|               |                                         |
|---------------|-----------------------------------------|
| theme         | auto (Sphinx theme pydata_sphinx_theme) |
| accent        | #006c34                                 |
| api_generator | autosummary                             |
| ignore        | tests/, scrap/, examples/               |
| agent_outputs | true                                    |
| aggregates    | md                                      |
| ai_artifacts  | true                                    |

## Package on PyPI

Latest release: 0.0.97, newer than the documented version (0.0.96).

## Reproduce

```bash
git clone https://github.com/addaix/hatchway && cd hatchway
git checkout 0efdedc6b2f4f08454b1c2dcdc840446b487d355
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
