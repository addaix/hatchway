# About this build

This documentation was built on **2026-12-26 03:45 UTC** from commit 3f27c60 on branch main, for **hatchway 0.0.126** (from pyproject.toml).

#### NOTE
Nothing suggests a mismatch: the tree was clean at the commit above, and the documented version is the one on PyPI.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 3f27c607d6fea77406c4d0b66a860eb79b2da739 |
| Branch              | main                                     |
| Tags at this commit | 0.0.126                                  |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/hatchway       |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/hatchway                                                               |
| Run          | 51891959231                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 66152275d8286d75262ad4b016050ebb4813788f (in the history of the built commit) |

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

Latest release: 0.0.126, the same as the documented version.

## Reproduce

```bash
git clone https://github.com/addaix/hatchway && cd hatchway
git checkout 3f27c607d6fea77406c4d0b66a860eb79b2da739
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
