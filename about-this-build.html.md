# About this build

This documentation was built on **2026-12-21 23:29 UTC** from commit 950327e on branch main, for **hatchway 0.0.106** (from pyproject.toml).

#### NOTE
Nothing suggests a mismatch: the tree was clean at the commit above, and the documented version is the one on PyPI.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 950327e6f2cff571ddfe8a085203f4c31195dcba |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/hatchway       |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/hatchway                                                               |
| Run          | 50924950562                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 950327e6f2cff571ddfe8a085203f4c31195dcba (in the history of the built commit) |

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

Latest release: 0.0.106, the same as the documented version.

## Reproduce

```bash
git clone https://github.com/addaix/hatchway && cd hatchway
git checkout 950327e6f2cff571ddfe8a085203f4c31195dcba
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
