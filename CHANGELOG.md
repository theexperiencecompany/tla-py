# Changelog

## [0.2.0](https://github.com/theexperiencecompany/tla-py/compare/v0.1.0...v0.2.0) (2026-12-18)


### Features

* check real async code against stand-ins, with I/O faults, logical time and replay ([1c0f388](https://github.com/theexperiencecompany/tla-py/commit/1c0f38863963c8e6f7a0495babb4ac485afce3d2))
* check real async code against stand-ins, with I/O faults, logical time and replay ([8e7f778](https://github.com/theexperiencecompany/tla-py/commit/8e7f778695f8d730a01359b8236a8d7064ce43c0))
* publish a ready-to-run container image (Python, Java, TLC) and attach builds to each GitHub release ([87d1f9b](https://github.com/theexperiencecompany/tla-py/commit/87d1f9b082051ce58745051fe5f7c5df1fa5108a))
* publish to PyPI with release-please; download the pinned TLC on first use ([c17556e](https://github.com/theexperiencecompany/tla-py/commit/c17556e2c77dc18d02ac2037eccaf73910e556b5))
* tla-py, an explicit-state model checker for Python modules ([53bee18](https://github.com/theexperiencecompany/tla-py/commit/53bee182e361d82e43589697e3d7ca6217b58b68))


### Bug Fixes

* build the tla_py package under the tla-python distribution name ([f54c4d4](https://github.com/theexperiencecompany/tla-py/commit/f54c4d4a8666bf3dbb87f4be5818b80fd9ca8908))
* finish closing a discarded task whose finally block awaits, so the GC never runs it against live state ([23a5c7d](https://github.com/theexperiencecompany/tla-py/commit/23a5c7d0d535e89e7da3db3b1ce360b48c042e1d))
* run stand-ins on a virtual-time loop so a polling stand-in costs no real time, and never swallow tla-py's own stand-in errors ([14caaa9](https://github.com/theexperiencecompany/tla-py/commit/14caaa9246ea67790e3198b02967e4250216e688))
* ship the tla_py package in the tla-python wheel ([303225b](https://github.com/theexperiencecompany/tla-py/commit/303225bf6e6235d3e877f16274a110d7345ee666))
* support fakeredis 2.34 through 2.41 by reading only what every release has ([9805f11](https://github.com/theexperiencecompany/tla-py/commit/9805f11bb19214c7f0f723962c21f6cb7c723d25))


### Documentation

* a six-page documentation site built with Zensical, published to GitHub Pages ([dbd9108](https://github.com/theexperiencecompany/tla-py/commit/dbd91088ab75fd64cda31053d9b196d71cf33ad1))
* license tla-py under MIT ([72c35ac](https://github.com/theexperiencecompany/tla-py/commit/72c35ac23c70a496abf14552e2e5ad536e5380b0))
* rewrite the pages in plain language, examples first ([b957ee1](https://github.com/theexperiencecompany/tla-py/commit/b957ee181ae31d7f5498e693d5e3b023733ecc22))
