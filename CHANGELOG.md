# Changelog

## [0.8.0](https://github.com/theexperiencecompany/tla-py/compare/v0.7.0...v0.8.0) (2026-12-25)


### Features

* skip orders of async steps with --skip-orders, and look for bugs past --max-states ([#81](https://github.com/theexperiencecompany/tla-py/issues/81)) ([ac53479](https://github.com/theexperiencecompany/tla-py/commit/ac5347965648e8aef6eff575fb5ddc9932220d8b))


### Bug Fixes

* count how much of a queue's work is left once code waits for it or says some is done ([#98](https://github.com/theexperiencecompany/tla-py/issues/98)) ([f40e7c2](https://github.com/theexperiencecompany/tla-py/commit/f40e7c2e813d1c0d0f76a77cc0cededf0ee48e5f))


### Performance Improvements

* count Redis servers that hold the same keys as one state, whatever order they were made in ([#97](https://github.com/theexperiencecompany/tla-py/issues/97)) ([e52f4f3](https://github.com/theexperiencecompany/tla-py/commit/e52f4f3bc2cf332734bf841a77e5b4a6f9d76edd))

## [0.7.0](https://github.com/theexperiencecompany/tla-py/compare/v0.6.0...v0.7.0) (2026-12-25)


### Features

* a loop over a set may wait for each thing in it ([#88](https://github.com/theexperiencecompany/tla-py/issues/88)) ([f448089](https://github.com/theexperiencecompany/tla-py/commit/f448089b7734fae6e8550eade7b6578f9262e268))
* check code that takes paths, files and callbacks ([#75](https://github.com/theexperiencecompany/tla-py/issues/75)) ([3ed968a](https://github.com/theexperiencecompany/tla-py/commit/3ed968af97ab18f9726619f328cfd390b663046f))
* find races from your tests, with no rule written ([#91](https://github.com/theexperiencecompany/tla-py/issues/91)) ([3a1419f](https://github.com/theexperiencecompany/tla-py/commit/3a1419f9ff187c68a23c75d5fcaa9ea45be7e4fd))
* take inputs from a project's own tests ([#78](https://github.com/theexperiencecompany/tla-py/issues/78)) ([c9e12f7](https://github.com/theexperiencecompany/tla-py/commit/c9e12f7595321809251119234e0af5d93a54b2f4))


### Bug Fixes

* a check leaves nothing behind in the temporary folder ([#83](https://github.com/theexperiencecompany/tla-py/issues/83)) ([8b22612](https://github.com/theexperiencecompany/tla-py/commit/8b22612bea4d14950472d785c912314fde7a5b28))
* check code whose state holds a running task or a waiting queue ([#89](https://github.com/theexperiencecompany/tla-py/issues/89)) ([d420bf8](https://github.com/theexperiencecompany/tla-py/commit/d420bf82f207d90cbb17511f032c85daa56c5f34))
* checks agree with Python 3.13 and 3.14 ([#85](https://github.com/theexperiencecompany/tla-py/issues/85)) ([ff3c973](https://github.com/theexperiencecompany/tla-py/commit/ff3c973167f1b4721ca431084d49f9b2cedb5331))
* count what a held value holds, for every kind of value ([#94](https://github.com/theexperiencecompany/tla-py/issues/94)) ([7e38fd3](https://github.com/theexperiencecompany/tla-py/commit/7e38fd36fe60fb143e8b33cda3dc29ed3918af27))
* follow a task into the code it waits for, through what asyncio puts in between ([#84](https://github.com/theexperiencecompany/tla-py/issues/84)) ([e8b1d74](https://github.com/theexperiencecompany/tla-py/commit/e8b1d747035e623e2eae5635d8ada495ab1c1a9e))
* leave a slot hidden behind a property alone ([#87](https://github.com/theexperiencecompany/tla-py/issues/87)) ([785ed8f](https://github.com/theexperiencecompany/tla-py/commit/785ed8f803a33eb92c98785bd9ee6c853957bd78))
* name a request by its slot, so a timeout around a call doesn't stop the check ([#92](https://github.com/theexperiencecompany/tla-py/issues/92)) ([d079dc5](https://github.com/theexperiencecompany/tla-py/commit/d079dc5c444a1cbb6743dcc2636822911c736951))
* names of nested functions, tasks of earlier replays, and a stray warning ([#95](https://github.com/theexperiencecompany/tla-py/issues/95)) ([41d1f01](https://github.com/theexperiencecompany/tla-py/commit/41d1f0185c74ef64370187d14f4caccbc0d4b39e))
* record the tests of a package in a folder without an __init__.py ([#86](https://github.com/theexperiencecompany/tla-py/issues/86)) ([17ec01d](https://github.com/theexperiencecompany/tla-py/commit/17ec01d263abf4c4bceab58cb400607cd988e548))
* tell suspended code apart by everything it holds ([#82](https://github.com/theexperiencecompany/tla-py/issues/82)) ([8130de6](https://github.com/theexperiencecompany/tla-py/commit/8130de603ef58401ad0cd1bc2a9f2189fe1965a1))


### Performance Improvements

* go on from where the tasks stand instead of starting again for every step ([#80](https://github.com/theexperiencecompany/tla-py/issues/80)) ([71957fb](https://github.com/theexperiencecompany/tla-py/commit/71957fb0c9238939cfe7f881280b7a2ed525283c))


### Documentation

* give the navbar the tla-py mark and the site's own style ([#79](https://github.com/theexperiencecompany/tla-py/issues/79)) ([50c5ece](https://github.com/theexperiencecompany/tla-py/commit/50c5ece75d8352f5f099fa7ae27b0277701fd914))
* make every page look like one site ([#77](https://github.com/theexperiencecompany/tla-py/issues/77)) ([a7e73da](https://github.com/theexperiencecompany/tla-py/commit/a7e73da32e219cd946804970029ed5bc2fd59710))
* say up front that tla-py can start from a project's tests ([#93](https://github.com/theexperiencecompany/tla-py/issues/93)) ([e859eba](https://github.com/theexperiencecompany/tla-py/commit/e859eba8979205bc2782646fe77eb0dcce814168))

## [0.6.0](https://github.com/theexperiencecompany/tla-py/compare/v0.5.0...v0.6.0) (2026-12-24)


### Features

* check functions without type hints, by working out what they take ([#72](https://github.com/theexperiencecompany/tla-py/issues/72)) ([a7ef2d5](https://github.com/theexperiencecompany/tla-py/commit/a7ef2d53307ed7d7aac633d602851cf41e7ed123))


### Bug Fixes

* TLC downloads again on a new machine ([#74](https://github.com/theexperiencecompany/tla-py/issues/74)) ([4dbb004](https://github.com/theexperiencecompany/tla-py/commit/4dbb00409c42331e4f42c432e06c12d0847c2a82))


### Documentation

* add four fixed GAIA bugs in saving and sharing data ([#71](https://github.com/theexperiencecompany/tla-py/issues/71)) ([3edc7d4](https://github.com/theexperiencecompany/tla-py/commit/3edc7d4def26a54e76501c982b0925030fbfe3e6))
* the site moves to tla-py.com ([#69](https://github.com/theexperiencecompany/tla-py/issues/69)) ([a5f3f10](https://github.com/theexperiencecompany/tla-py/commit/a5f3f10cc78c97024d439ec2fcec36d31fd48aaf))

## [0.5.0](https://github.com/theexperiencecompany/tla-py/compare/v0.4.1...v0.5.0) (2026-12-23)


### Features

* check a model with Manyan, no Java needed (--engine manyan) ([#60](https://github.com/theexperiencecompany/tla-py/issues/60)) ([39879f6](https://github.com/theexperiencecompany/tla-py/commit/39879f642f7d2ab2ffc90b52fc906923bb01fbc9))
* check classes, with every method in every order ([#68](https://github.com/theexperiencecompany/tla-py/issues/68)) ([c0413ca](https://github.com/theexperiencecompany/tla-py/commit/c0413ca167060643c1cb347d803a928da060e68e))
* check state in objects and other files, methods as actions, and carry on when TLC can't ([#65](https://github.com/theexperiencecompany/tla-py/issues/65)) ([f010e40](https://github.com/theexperiencecompany/tla-py/commit/f010e40c0ae3279332cec0d628aad14ba86c4d40))


### Bug Fixes

* a type hint only a type checker can resolve no longer loses the whole file ([#67](https://github.com/theexperiencecompany/tla-py/issues/67)) ([ab6ab0e](https://github.com/theexperiencecompany/tla-py/commit/ab6ab0ecc36020668b30b4aa1b1eabb9599d6bc2))
* compare the states TLC and Python reach, and check enums, floats, bounds and cycles exactly ([#64](https://github.com/theexperiencecompany/tla-py/issues/64)) ([d14a4ca](https://github.com/theexperiencecompany/tla-py/commit/d14a4caed357ffff9e39dc1bd18cd7770867b462))
* reject empty Python models and retain cross-check coverage warnings ([#58](https://github.com/theexperiencecompany/tla-py/issues/58)) ([8112301](https://github.com/theexperiencecompany/tla-py/commit/8112301dc41adb26f9ccc165aad28f49b740f517))


### Documentation

* group the GAIA bugs by the part of GAIA they were in ([#63](https://github.com/theexperiencecompany/tla-py/issues/63)) ([6e35ead](https://github.com/theexperiencecompany/tla-py/commit/6e35ead87da60b2c3f8b3156cca17e2c4e4e4740))
* lead with install and how it works; the example comes after ([#53](https://github.com/theexperiencecompany/tla-py/issues/53)) ([8fd3e0d](https://github.com/theexperiencecompany/tla-py/commit/8fd3e0d45b62ec227016f464da8151f8a95b27eb))
* link preview images and Open Graph tags on every page ([#46](https://github.com/theexperiencecompany/tla-py/issues/46)) ([0e295b5](https://github.com/theexperiencecompany/tla-py/commit/0e295b567f3882dc92bb1d94efac24e6128710a9))
* link preview images in the docs' dark style ([#48](https://github.com/theexperiencecompany/tla-py/issues/48)) ([b77d7e8](https://github.com/theexperiencecompany/tla-py/commit/b77d7e8ac53418238c7d673dd45079b653a59e96))
* link the demo video from the README ([#49](https://github.com/theexperiencecompany/tla-py/issues/49)) ([ec1455f](https://github.com/theexperiencecompany/tla-py/commit/ec1455f0b4313456042af49e3bbd38652064034d))
* list the bugs tla-py found in GAIA ([#62](https://github.com/theexperiencecompany/tla-py/issues/62)) ([f2e9650](https://github.com/theexperiencecompany/tla-py/commit/f2e9650100c4667f95093b6a68a1d896e3f9fab0))
* list withdrawn reports, show fixed bugs first, and raise the bar for a find ([#61](https://github.com/theexperiencecompany/tla-py/issues/61)) ([28ae039](https://github.com/theexperiencecompany/tla-py/commit/28ae0392814f83685372341a22352549a046e923))
* play the launch video in the README ([#50](https://github.com/theexperiencecompany/tla-py/issues/50)) ([e733f94](https://github.com/theexperiencecompany/tla-py/commit/e733f9481efd335b7b45becf94b5f6f71da897cb))
* remove the duplicated README footer ([#54](https://github.com/theexperiencecompany/tla-py/issues/54)) ([61888ab](https://github.com/theexperiencecompany/tla-py/commit/61888abea504d98095f33a3806643f0b65ca3437))
* rewrite the README and docs pages for a reader new to tla-py ([#51](https://github.com/theexperiencecompany/tla-py/issues/51)) ([57e7348](https://github.com/theexperiencecompany/tla-py/commit/57e734819b748cc57945321ec14ccceea1850360))
* show the README trace from the first buyer ([#52](https://github.com/theexperiencecompany/tla-py/issues/52)) ([4b3d63e](https://github.com/theexperiencecompany/tla-py/commit/4b3d63e8ea0ea99117704f134b2f4ee9e4d72f55))

## [0.4.1](https://github.com/theexperiencecompany/tla-py/compare/v0.4.0...v0.4.1) (2026-12-21)


### Performance Improvements

* an unchanged model skips TLC, and library code translates 40% faster ([9ce1422](https://github.com/theexperiencecompany/tla-py/commit/9ce1422ed9589196d8f4a3b24832b36b68ef467f))


### Documentation

* a short README; Python support, parity and contributing notes move to their own pages ([#44](https://github.com/theexperiencecompany/tla-py/issues/44)) ([4f0e407](https://github.com/theexperiencecompany/tla-py/commit/4f0e407307fd1b255ff597abeb6681282795041f))
* how to clear TLC's kept output ([8d06154](https://github.com/theexperiencecompany/tla-py/commit/8d06154dc61d3bd5db9a5d696c1f2f72a7da394e))

## [0.4.0](https://github.com/theexperiencecompany/tla-py/compare/v0.3.0...v0.4.0) (2026-12-20)


### Features

* a C function is translated from the pure-Python version its module falls back to ([6b54bdb](https://github.com/theexperiencecompany/tla-py/commit/6b54bdb6843d6c0ca9431e1c32ead70c1b5506b2))
* a call that changes state may sit in one arm of an if-expression or the right of and/or ([4e69415](https://github.com/theexperiencecompany/tla-py/commit/4e69415b11df20abe6d4e2e7ae862599f1603e96))
* a regular expression the code builds at run time is compiled when the call runs ([64f7387](https://github.com/theexperiencecompany/tla-py/commit/64f738741092f1afeb78706b79995ab732f24f71))
* a str may hold every ASCII character, control characters included ([4c382ca](https://github.com/theexperiencecompany/tla-py/commit/4c382ca272e3b28fc2f5023650e2a063f70a1a14))
* async for over the module's own async generators translates to TLA+ ([674964b](https://github.com/theexperiencecompany/tla-py/commit/674964b3be0ba740eca817fcda46175e5e5b31aa))
* async for over the module's own async generators translates to TLA+ ([6d067af](https://github.com/theexperiencecompany/tla-py/commit/6d067af152336378a28a0da65f7b8f26742ed6d8))
* bytes values: literals, encode and decode, and the text methods over bytes ([6628b3a](https://github.com/theexperiencecompany/tla-py/commit/6628b3aec5a8f0853e23e439388f6a5f8c12bb32))
* check whole async frameworks: every task scheduled, deterministic replays, crash mode ([#20](https://github.com/theexperiencecompany/tla-py/issues/20)) ([8bfee9e](https://github.com/theexperiencecompany/tla-py/commit/8bfee9ec6e0e7ae76da7ac099c4ff4f981d884f1))
* classes from other modules are translated from their class statements ([1d9a2b5](https://github.com/theexperiencecompany/tla-py/commit/1d9a2b589bede4f8da0cb98aab6d861f3b3f4160))
* classes with their own special methods, __slots__, type(x) and library exceptions ([b7c2dd8](https://github.com/theexperiencecompany/tla-py/commit/b7c2dd8b2a2a06bb643a2ad0940e612e86f1f6e9))
* classes with their own special methods, __slots__, type(x) and library exceptions ([7b059c3](https://github.com/theexperiencecompany/tla-py/commit/7b059c3de676d128f104397745c063769296d282))
* d[k] += 1 runs __missing__ too; the heap lanes fuzz namedtuples and dict subclasses ([e202dcd](https://github.com/theexperiencecompany/tla-py/commit/e202dcd237ef9ca4b7500c4f99ce1a80fd361477))
* float() of a string reads it exactly as CPython does ([7b44d6c](https://github.com/theexperiencecompany/tla-py/commit/7b44d6caea6adad0d2799431291882ac135283eb))
* float() of a string reads it exactly as CPython does, errors included ([0295d0b](https://github.com/theexperiencecompany/tla-py/commit/0295d0b4baeff99ce53966a74c17a26e78b70668))
* generators, lazily filled library caches, characters past ASCII, and ints past TLC's range ([de51b35](https://github.com/theexperiencecompany/tla-py/commit/de51b35bb1c0325211460326919d8143154cf07a))
* generators, lazily filled library caches, characters past ASCII, ints past TLC's range ([8a40399](https://github.com/theexperiencecompany/tla-py/commit/8a4039915341ce20f985ca8d8414024634275add))
* lambdas are values, [[]] * n shares its item, and pattern.sub takes a function ([fb67851](https://github.com/theexperiencecompany/tla-py/commit/fb67851b1fe8de523a7f1c3fe422f5722c0f46d3))
* lambdas as values, [[]] * n, and pattern.sub with a function ([a70e007](https://github.com/theexperiencecompany/tla-py/commit/a70e0075ba4c32ec540459e6ee3f29cbea4d3702))
* library code translated end to end: control characters, bytes, C fallbacks, built patterns, library classes ([8f18a2b](https://github.com/theexperiencecompany/tla-py/commit/8f18a2b0a9ef395469755935c6e5b8cba5fcb7fb))
* lists, dicts and sets are shared heap objects in async models too ([47f67fb](https://github.com/theexperiencecompany/tla-py/commit/47f67fba6046c3937915f036a4873ead2ceddd69))
* lists, dicts and sets are shared heap objects in async models too ([d658161](https://github.com/theexperiencecompany/tla-py/commit/d658161a28be48e5ecec23746046d3b49d94d4ef))
* lists, dicts, sets and iterators are shared heap objects in the TLA+ translation ([#26](https://github.com/theexperiencecompany/tla-py/issues/26)) ([2b28701](https://github.com/theexperiencecompany/tla-py/commit/2b28701b7097c4375ce16b75755691ab116b253a))
* namedtuples and dict subclasses are values that keep their class ([b7e961c](https://github.com/theexperiencecompany/tla-py/commit/b7e961c5b93af6ad2138c940b25388afbc2db39e))
* namedtuples and dict subclasses are values that keep their class ([745b21e](https://github.com/theexperiencecompany/tla-py/commit/745b21e11b9a5385e1ca925782b570fc58dd0368))
* super() calls and await inside finally are translated ([daf2a6f](https://github.com/theexperiencecompany/tla-py/commit/daf2a6f24a2dad5a6e289b510d8424abe4b65f60))
* super() method calls and an await inside finally are translated ([f8bb888](https://github.com/theexperiencecompany/tla-py/commit/f8bb8885b45fb77ea379c4fb58b3d6b3b9fc43d6))


### Bug Fixes

* a call through a variable fails at run time on a callee that doesn't fit, not at translation ([b106902](https://github.com/theexperiencecompany/tla-py/commit/b10690202a3c3c4613c5af6c933014541a60bcf0))
* a chained comparison inside a generator no longer crashes the translator ([c4cb64c](https://github.com/theexperiencecompany/tla-py/commit/c4cb64ce6e1398796f6ea76fc6c314c4aa899cf7))
* a lambda tla-py refuses stops library code only where it runs ([7cc4f58](https://github.com/theexperiencecompany/tla-py/commit/7cc4f58df3a2aa9607cbfbb73beb89f479d59ca7))
* a loop over a dict whose keys change at one size stops at a gap, and keying it no longer crashes ([350c729](https://github.com/theexperiencecompany/tla-py/commit/350c72943eb2f8a7a241ce11a01064bb2533171d))
* a step's written fields follow calls made through Call ([4fca381](https://github.com/theexperiencecompany/tla-py/commit/4fca38127b1a8dc95a6a71a66adc00f9b0bd1b33))
* an invariant may call pattern.sub with a function ([4d5ae04](https://github.com/theexperiencecompany/tla-py/commit/4d5ae042c4ca571d738ae9d896c4b7cd5bce8e25))
* d.get(k, default) returns the default itself, not a copy ([f45ad4b](https://github.com/theexperiencecompany/tla-py/commit/f45ad4bc35ea1b6d2b351044e2734a0d14ac35a4))
* dict(d) shares d's values, as Python's shallow copy does ([e295c07](https://github.com/theexperiencecompany/tla-py/commit/e295c07a1c95641dc19e2b9cbef8fe9c98afd1af))
* dict(d) shares d's values, as Python's shallow copy does ([9636df5](https://github.com/theexperiencecompany/tla-py/commit/9636df57f4891a17093990822b764aa1aa4d313c))
* explain names library code as the library names it, not by tla-py's grafted names ([5bf9504](https://github.com/theexperiencecompany/tla-py/commit/5bf9504cec22e08821b25004f440fb1596cce2c4))
* Pattern.search, match and fullmatch start at pos and stop at endpos ([d7e06f9](https://github.com/theexperiencecompany/tla-py/commit/d7e06f921dcdbca6f37acd11f4cf043d5715c83d))
* Pattern.search, match and fullmatch start at pos and stop at endpos ([#28](https://github.com/theexperiencecompany/tla-py/issues/28)) ([e622917](https://github.com/theexperiencecompany/tla-py/commit/e62291733256209369c2cf1e02a58fa95117a3d6))
* the alphabet reads only plain data from classes and objects, never a Pydantic model's machinery ([ecc2d9b](https://github.com/theexperiencecompany/tla-py/commit/ecc2d9b272d6b7121f7e42293422a6d61b4b4781))
* the async engine keys a namedtuple or dict subclass by its contents ([1ba96d9](https://github.com/theexperiencecompany/tla-py/commit/1ba96d94c2d157a338fc6f91aaec88c3f074f2a4))
* TLC gets a 64 MB thread stack, so a deep chain of calls doesn't overflow it ([b1d7dd0](https://github.com/theexperiencecompany/tla-py/commit/b1d7dd0a25e38a7e46c1f133441071c863115360))


### Performance Improvements

* a translated function call is a leaf to TLC's level walk, so library models start at once ([ac3ff94](https://github.com/theexperiencecompany/tla-py/commit/ac3ff947b8e8dbf48bf01d52db7477420a068b6f))
* TLC starts library models at once (calls are leaves to its level walk) ([5f88509](https://github.com/theexperiencecompany/tla-py/commit/5f885094f7658d664cd2a9d8906672d69213353b))


### Documentation

* 23 more bug pages (round 2) ([#37](https://github.com/theexperiencecompany/tla-py/issues/37)) ([03d016b](https://github.com/theexperiencecompany/tla-py/commit/03d016b19e68080e69f5f5f5d3dd70b0a55b5580))
* 30 more bug pages (round 3) and round-2 issue links ([#38](https://github.com/theexperiencecompany/tla-py/issues/38)) ([63c5734](https://github.com/theexperiencecompany/tla-py/commit/63c573408a6aa25f12333986f57e534e88665d13))
* a short homepage for newcomers; red/green diffs and fix sizes on bug pages ([#29](https://github.com/theexperiencecompany/tla-py/issues/29)) ([9f6b737](https://github.com/theexperiencecompany/tla-py/commit/9f6b737c08c68e80d6dc5ee54c3b046706509cc4))
* async for over the module's own async generators translates ([7bc7c2b](https://github.com/theexperiencecompany/tla-py/commit/7bc7c2b2a5838a745f8f62d9a27e22c9832a4194))
* bugs found in Python libraries (24 pages) ([#23](https://github.com/theexperiencecompany/tla-py/issues/23)) ([cc66650](https://github.com/theexperiencecompany/tla-py/commit/cc6665030302cddd1dce523093ee5b92ec6f41b1))
* calmer site styling, a left sidebar on every page and quieter charts ([#32](https://github.com/theexperiencecompany/tla-py/issues/32)) ([b06defc](https://github.com/theexperiencecompany/tla-py/commit/b06defc1836b01ad0ba90e7084971456c85aad1c))
* finding bugs, the method for scanning a codebase alone or with agents, and its skill ([#18](https://github.com/theexperiencecompany/tla-py/issues/18)) ([1307445](https://github.com/theexperiencecompany/tla-py/commit/130744562d79037d879862c8e1abcffe2d9934ac))
* generators, library caches and characters past ASCII, in plain words ([d8b9b54](https://github.com/theexperiencecompany/tla-py/commit/d8b9b542b8525a5696406cf0a8ed2d5fbd728b84))
* library code translated from its source, in plain words; tick classes and objects ([c1b08b7](https://github.com/theexperiencecompany/tla-py/commit/c1b08b78661036af1c4af693a7e80ffef4eadfe1))
* namedtuples and dict subclasses from a library translate too ([bf75322](https://github.com/theexperiencecompany/tla-py/commit/bf75322f85d8f7a27040b4c967fd2b2486835e4d))
* redesign the homepage and Bugs found page ([#31](https://github.com/theexperiencecompany/tla-py/issues/31)) ([5702997](https://github.com/theexperiencecompany/tla-py/commit/570299708feec4740cff08ce97edd27a7c25d13c))
* say where library code tla-py can't translate stops ([e192dbd](https://github.com/theexperiencecompany/tla-py/commit/e192dbd15e61f8ecdc53f8e519a789c72cee0e3a))
* show live GitHub issue and PR status on bug pages ([#30](https://github.com/theexperiencecompany/tla-py/issues/30)) ([0d9616e](https://github.com/theexperiencecompany/tla-py/commit/0d9616e1e628584ea7d59bede661e366ec15e800))
* special methods, __slots__, type(x) and library exceptions, in plain words ([cf3fe91](https://github.com/theexperiencecompany/tla-py/commit/cf3fe913faf53402e50863250b7d5a299efb17bb))

## [0.3.0](https://github.com/theexperiencecompany/tla-py/compare/v0.2.0...v0.3.0) (2026-12-19)


### Features

* always, eventually, leads_to, fairness and constraints in both engines ([#10](https://github.com/theexperiencecompany/tla-py/issues/10)) ([da1a269](https://github.com/theexperiencecompany/tla-py/commit/da1a2696f305e8cdc3772a1b837aaa88cc3ee056))
* cap a function's argument lists at 10,000 and name its widest parameter when refused ([6eccf02](https://github.com/theexperiencecompany/tla-py/commit/6eccf0276fcb59ede2fd986f8445279f044f8d57))
* check Pydantic/dataclass parameters, decorated functions, objects and keyword calls ([#7](https://github.com/theexperiencecompany/tla-py/issues/7)) ([acd65de](https://github.com/theexperiencecompany/tla-py/commit/acd65decba863e25dbc1dfba69d5fe1992269857))
* datetime and timedelta: construction, arithmetic, comparison, isoformat, strftime, attributes; refuse the current time ([2d86024](https://github.com/theexperiencecompany/tla-py/commit/2d86024a3897a7110f6cd868f90663336f7f6ca9))
* dict.fromkeys ([3d8fa3e](https://github.com/theexperiencecompany/tla-py/commit/3d8fa3e05e9362d8910f12c9bc9f4775221a0054))
* every built-in exception class, and except clauses that name a library's exception class ([d0a037e](https://github.com/theexperiencecompany/tla-py/commit/d0a037e0f1fe990ea2d5b3606395f6628cde7bf9))
* exact ** on ints and floats; fix float modulo message and wide right shifts ([ae9c3ae](https://github.com/theexperiencecompany/tla-py/commit/ae9c3ae4aaa21a7adcbd34e686ed1d9691d1fd88))
* exact dyadic floats, true division, float formatting; tabs and newlines in strings; splitlines ([f635a5b](https://github.com/theexperiencecompany/tla-py/commit/f635a5b6e06c7c5eec12f4a5a2c22b2d18c69ce8))
* exact floats, datetime and timedelta ([10b0672](https://github.com/theexperiencecompany/tla-py/commit/10b067268a9ed11645776efb3cd260dd027d9842))
* format templates held in unwritten module variables; a metric's .labels(...) as a statement ([811ce25](https://github.com/theexperiencecompany/tla-py/commit/811ce254568237e51b0a40163ea6c61722294782))
* raise X from None, from a class, or from the exception being handled ([e6fe063](https://github.com/theexperiencecompany/tla-py/commit/e6fe06330a7099c343763773c508f0a6a2f3df6f))
* re.sub with a replacement the code computes ([b547769](https://github.com/theexperiencecompany/tla-py/commit/b54776989657d9cd741a6ea91e8d1535ea369019))
* regular expressions matched as CPython does, raise from, and smaller gaps ([9785b47](https://github.com/theexperiencecompany/tla-py/commit/9785b47a045484c4c7c9f4265c0f664484c2d307))
* regular expressions: search, match, fullmatch, sub, findall, finditer, split and escape, matched in sre's order over CPython's own character classes ([5605905](https://github.com/theexperiencecompany/tla-py/commit/5605905669f530ecc4ea53bee7a86673534d82ca))
* str.format on a module-level template ([1a49a40](https://github.com/theexperiencecompany/tla-py/commit/1a49a401ce48d3f37bd553d56579b242eb983ee3))
* string ordering, indexing, search and iteration in the runtime; PyLib for built-in calls ([17d00f7](https://github.com/theexperiencecompany/tla-py/commit/17d00f70533733537b097f00f1c188e9c9b3fa9d))
* TLA-ts parity: TLA+ specs, TLC options, --frame, several files, TLAPM proofs, Python API ([#11](https://github.com/theexperiencecompany/tla-py/issues/11)) ([7df734e](https://github.com/theexperiencecompany/tla-py/commit/7df734ecdc71c9cde81057a62ba956ab79c60e54))
* translate built-in and library calls exactly (str, formatting, sorting, logging, metrics, json) and fix two silent passes ([a8f4106](https://github.com/theexperiencecompany/tla-py/commit/a8f41065728cccf95377aba6788957a19334c1b8))
* translate functions a model imports from other modules from their own source; stop where a call reaches one that can't be ([054b4f1](https://github.com/theexperiencecompany/tla-py/commit/054b4f1e77a9ae17d42724a2febc093e90e4c3b3))
* translate Prometheus metric calls with the client's checks; metrics and loggers are no state ([8492f37](https://github.com/theexperiencecompany/tla-py/commit/8492f37c91da5a75aca152ee9f939cdd0919b370))
* translate str methods, formatting, sorting with keys, iterators, json.dumps and logging calls ([f516028](https://github.com/theexperiencecompany/tla-py/commit/f516028a0cb2b7762235b4a92b132dd01bd4b9f1))
* translate the library functions a model imports from their own source ([998070c](https://github.com/theexperiencecompany/tla-py/commit/998070ca15295ac9379bcd6347a025546e1dd393))
* type(x).__name__ ([96e6a38](https://github.com/theexperiencecompany/tla-py/commit/96e6a38e871312edb3f1658c885538b0c84880dd))
* typing.cast is its value ([aa100f9](https://github.com/theexperiencecompany/tla-py/commit/aa100f90c82b1a3f66c247f8fe0d1fe46310e7dc))
* walrus bindings, starred unpacking, bitwise operators, sorting a set ([9a06f26](https://github.com/theexperiencecompany/tla-py/commit/9a06f260268dc831a03085941247143b11098e91))


### Bug Fixes

* --explain counts a function only if it runs end to end; a call to an untranslated library method is its reason ([0d1ffc2](https://github.com/theexperiencecompany/tla-py/commit/0d1ffc2a6803da8670ecf74e2a94b1b9c0a08aa6))
* a module-level compiled pattern is a constant, not state ([adcc15c](https://github.com/theexperiencecompany/tla-py/commit/adcc15c3c5ab53fe2cb5fb9e6a89ddb796694278))
* asyncio's own functions are scheduling, never grafted ([51d7f59](https://github.com/theexperiencecompany/tla-py/commit/51d7f59419e545847b7b54adf208c3ebee1e7c36))
* declared no-effect methods on objects the model tracks as state; re-read the declaration when pyproject changes ([3456e25](https://github.com/theexperiencecompany/tla-py/commit/3456e255635e6982d45ef87b04c4ef7b826cc5f7))
* describe functions in main's order, so TLC meets strings in the same order and state counts at a violation match ([3aa6ad5](https://github.com/theexperiencecompany/tla-py/commit/3aa6ad5c12cc20145ad24c28f8cbed2776814299))
* refuse awaits that need an asyncio task (wait_for with a timeout) instead of passing silently; check actions defined under module-level if, try and with blocks ([28b6132](https://github.com/theexperiencecompany/tla-py/commit/28b613201fb7a4702df29088bce70fee5bd116f3))
* refuse environment declarations inside an action; read the logical clock under every name a module bound time, monotonic and perf_counter to ([a1c3844](https://github.com/theexperiencecompany/tla-py/commit/a1c384474c5920aea6e3c981fc13b4077bb5a303))
* report a set of objects reached after a step as a limit of the check, not a crash ([6dce85c](https://github.com/theexperiencecompany/tla-py/commit/6dce85c7ec59eb65976a5433ed48f3fe00f57d30))
* restore and key a fakeredis server's Lua script cache between replays ([117f70e](https://github.com/theexperiencecompany/tla-py/commit/117f70e719cf973e438e98ff0d7377239a9d393a))
* restore typing.cast, which the merge of semantics dropped ([9264295](https://github.com/theexperiencecompany/tla-py/commit/9264295bfb2548e492abb92e7165d72c54bc39e2))
* review findings: kwargs never repeat a parameter, pass-through wrappers must call what they wrap, caches stay bypassed, validators can't change the next combination, and in-place changes refused where a copy would show ([8b7e8d0](https://github.com/theexperiencecompany/tla-py/commit/8b7e8d0f96a825646056e2f01c96cf0819d30361))
* say that objects in async functions aren't translated yet, instead of a hoisting message ([ce76d78](https://github.com/theexperiencecompany/tla-py/commit/ce76d7800c6a2715149971e07dec5c3867d97593))
* timestamps and total_seconds of large values; conformance probes import datetime ([307a283](https://github.com/theexperiencecompany/tla-py/commit/307a28390e679436e4888094109bd781249be642))
* TLC traces carry floats, datetimes and timedeltas back; a compiled pattern's methods before other module objects ([0e26b64](https://github.com/theexperiencecompany/tla-py/commit/0e26b64a490962d525daed3f023c91169990575a))


### Performance Improvements

* check large models 13-23x faster in TLC, with the same verdicts, state counts and traces ([09cb706](https://github.com/theexperiencecompany/tla-py/commit/09cb706b1eacb1a919e6cdd147b4f15f5dfe8f20))
* compare and copy only the state fields an action's TLA+ can write; skip the unchanged-state check for properties that write none ([f23b75f](https://github.com/theexperiencecompany/tla-py/commit/f23b75fa75e1ff3abb8e96f2130fb879c3674aa4))
* race parallel TLC workers only on idle cores ([fa38e30](https://github.com/theexperiencecompany/tla-py/commit/fa38e30d8ad0993caf923e2b771d1d81df0da315))


### Documentation

* checklist of parity with TLA-ts in the README ([38fbda7](https://github.com/theexperiencecompany/tla-py/commit/38fbda7e9a87d9b94cc7587d897c217d4ce960d2))
* llms.txt, the whole tool on one page for AI agents ([#12](https://github.com/theexperiencecompany/tla-py/issues/12)) ([c862dfc](https://github.com/theexperiencecompany/tla-py/commit/c862dfcb193b1b3827ff4ddc33902b0776f58325))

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
