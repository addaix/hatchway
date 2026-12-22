# About this build

This documentation was built on **2026-12-22 00:01 UTC** from commit 82f2379 on branch main, for **hatchway 0.0.110** (from pyproject.toml).

#### NOTE
Nothing suggests a mismatch: the tree was clean at the commit above, and the documented version is the one on PyPI.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 82f23791bc838c0486d1c070eb24485333d0e37b |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/hatchway       |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/hatchway                                                               |
| Run          | 50930464522                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 82f23791bc838c0486d1c070eb24485333d0e37b (in the history of the built commit) |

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

Latest release: 0.0.110, the same as the documented version.

## Reproduce

```bash
git clone https://github.com/addaix/hatchway && cd hatchway
git checkout 82f23791bc838c0486d1c070eb24485333d0e37b
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
