# Bugs found

tla-py found these 24 bugs in Python libraries. Each page has the model, tla-py's output and a fix of a few lines. A second, independent pass re-ran each model on the library's latest release, checked the documented promise and searched for earlier reports. See [Finding bugs](../finding-bugs.md) for the method.

- [tinycss2](tinycss2-unclosed-string-block.md): tinycss2 serializes a closing bracket inside an unclosed string in a block.
- [tinycss2](tinycss2-bad-string-newline.md): tinycss2's bad-string placeholder gains a newline on every serialize/parse pass.
- [num2words](num2words-italian-scientific-float.md): num2words raises IndexError for small or large Italian floats.
- [num2words](num2words-ukrainian-scientific-float.md): num2words raises ValueError for small or large Ukrainian floats.
- [tinycss2](tinycss2-chromatic-adaptation.md): tinycss2 converts xyz-d65 and Oklab colors to Lab without D65-to-D50 chromatic adaptation.
- [tinycss2](tinycss2-lightness-clamping.md): tinycss2 does not clamp Lab/Oklab lightness or Oklch chroma at parse time.
- [tinycss2](tinycss2-hsl-negative-saturation.md): tinycss2 leaves negative hsl() saturation unclamped.
- [tinycss2](tinycss2-rgb-clamping.md): tinycss2 does not clamp out-of-range rgb() components at parse time.
- [tinycss2](tinycss2-device-cmyk-none.md): tinycss2 crashes on valid device-cmyk() colors containing none.
- [tinycss2](tinycss2-empty-color-function.md): tinycss2.parse_color crashes on an empty color() function.
- [tinycss2](tinycss2-mixed-rgb-components.md): tinycss2 rejects modern rgb() colors that mix percentages and numbers.
- [tinycss2](tinycss2-uppercase-hue-units.md): tinycss2 rejects uppercase CSS angle units in color functions.
- [tinycss2](tinycss2-alpha-none.md): tinycss2 rejects the valid CSS Color 4 none keyword for alpha.
- [tinycss2](tinycss2-color-alpha-equality.md): tinycss2 Color objects compare equal while ignoring alpha, breaking hashing.
- [pyotp](pyotp-invalid-counter.md): pyotp.parse_uri accepts negative and oversized HOTP counters.
- [cpython](robotparser-encoded-slash.md): urllib.robotparser decodes percent-encoded slashes when normalizing paths.
- [cpython](robotparser-url-fragment.md): urllib.robotparser matches robots rules against URL fragments.
- [requests](requests-cidr-zero-mask.md): requests.utils.is_valid_cidr rejects the valid /0 network mask.
- [furl](furl-invalid-host-chars.md): furl accepts spaces and backslashes in hostnames without raising.
- [furl](furl-empty-port.md): furl rejects an empty port even though RFC 3986 allows it.
- [cpython](email-utils-trailing-comma.md): email.utils.getaddresses drops an address when a strict header has a trailing comma.
- [cpython](email-utils-subminute-offset.md): email.utils.format_datetime emits a six-digit zone for sub-minute UTC offsets.
- [email-validator](email-validator-ascii-email-empty-local.md): email-validator leaves ascii_email unset when an empty local part is allowed.
- [httpdate](httpdate-locale.md): httpdate formats HTTP dates with locale-dependent weekday and month names.

## Round 2 — text

- [bitmath](bitmath-best-prefix-bit.md): bitmath.Mib(1).best_prefix() returns 1024.0 Kib, not 1.0 Mib.
- [babel](babel-format-decimal-pattern-sections.md): babel.numbers.format_decimal(-1, format='#,##0;(#,##0);0') returns '(1);0', not '(1)'.
- [parsedatetime](parsedatetime-weekday-comma-date.md): parsedatetime returns 2020-06-01 for "Mon, 15 Jun 2020", not 2020-06-15.
- [parsedatetime](parsedatetime-twelve-hours.md): parsedatetime's "twelve hours" leaves the time at 08:00 instead of 20:00.
