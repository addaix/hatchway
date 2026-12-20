# About this build

This documentation was built on **2026-12-20 14:20 UTC** from commit 3a23d57 on branch main, for **hatchway 0.0.91** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.91) is behind the latest release on PyPI (0.0.92): `pip install hatchway` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 3a23d57a8815331db5082f9c6ca105708ce97dcb |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/hatchway       |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/hatchway                                                               |
| Run          | 50636342356                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 3a23d57a8815331db5082f9c6ca105708ce97dcb (in the history of the built commit) |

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

Latest release: 0.0.92, newer than the documented version (0.0.91).

## Reproduce

```bash
git clone https://github.com/addaix/hatchway && cd hatchway
git checkout 3a23d57a8815331db5082f9c6ca105708ce97dcb
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
