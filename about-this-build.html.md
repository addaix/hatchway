# About this build

This documentation was built on **2026-12-25 22:14 UTC** from commit 2ea8f4a on branch main, for **hatchway 0.0.121** (from pyproject.toml).

#### NOTE
Nothing suggests a mismatch: the tree was clean at the commit above, and the documented version is the one on PyPI.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 2ea8f4aad81a018e38e2e40ccca4525e2e36c900 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/hatchway       |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/hatchway                                                               |
| Run          | 51855357857                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 2ea8f4aad81a018e38e2e40ccca4525e2e36c900 (in the history of the built commit) |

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

Latest release: 0.0.121, the same as the documented version.

## Reproduce

```bash
git clone https://github.com/addaix/hatchway && cd hatchway
git checkout 2ea8f4aad81a018e38e2e40ccca4525e2e36c900
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
