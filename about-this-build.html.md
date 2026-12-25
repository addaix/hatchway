# About this build

This documentation was built on **2026-12-25 22:40 UTC** from commit 95c8d32 on branch main, for **hatchway 0.0.122** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.122) is behind the latest release on PyPI (0.0.123): `pip install hatchway` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 95c8d32a41351bed99fd40ed900cf577f46e4325 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/hatchway       |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/hatchway                                                               |
| Run          | 51858557166                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 95c8d32a41351bed99fd40ed900cf577f46e4325 (in the history of the built commit) |

## Tools

|          |         |
|----------|---------|
| epythet  | 0.2.32  |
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

Latest release: 0.0.123, newer than the documented version (0.0.122).

## Reproduce

```bash
git clone https://github.com/addaix/hatchway && cd hatchway
git checkout 95c8d32a41351bed99fd40ed900cf577f46e4325
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
