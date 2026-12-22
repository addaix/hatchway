# About this build

This documentation was built on **2026-12-22 00:57 UTC** from commit ac169b5 on branch main, for **hatchway 0.0.113** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.113) is ahead of the latest release on PyPI (0.0.112): these docs describe unreleased code.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | ac169b5e1b567890470875429ef3600d06b664ff |
| Branch              | main                                     |
| Tags at this commit | 0.0.113                                  |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/hatchway       |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/hatchway                                                               |
| Run          | 50939540050                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | c9de45d5359d426a029b8f8ea820ac5a1f583769 (in the history of the built commit) |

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

Latest release: 0.0.112, older than the documented version (0.0.113).

## Reproduce

```bash
git clone https://github.com/addaix/hatchway && cd hatchway
git checkout ac169b5e1b567890470875429ef3600d06b664ff
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
