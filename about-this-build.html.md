# About this build

This documentation was built on **2026-12-23 15:48 UTC** from commit 4b92811 on branch main, for **hatchway 0.0.114** (from pyproject.toml).

#### NOTE
Nothing suggests a mismatch: the tree was clean at the commit above, and the documented version is the one on PyPI.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 4b92811d2da7b02f7fb5aae511f2b6590a78d9d4 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/hatchway       |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/hatchway                                                               |
| Run          | 51372765422                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 4b92811d2da7b02f7fb5aae511f2b6590a78d9d4 (in the history of the built commit) |

## Tools

|          |         |
|----------|---------|
| epythet  | 0.2.28  |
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

Latest release: 0.0.114, the same as the documented version.

## Reproduce

```bash
git clone https://github.com/addaix/hatchway && cd hatchway
git checkout 4b92811d2da7b02f7fb5aae511f2b6590a78d9d4
pip install "epythet==0.2.28"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
