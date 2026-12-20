# Bugs found

tla-py found these 24 bugs in Python libraries. Each page has the model, tla-py's output and a fix of a few lines. A second, independent pass re-ran each model on the library's latest release, checked the documented promise and searched for earlier reports. See [Finding bugs](../finding-bugs.md) for the method.

- [tinycss2](tinycss2-unclosed-string-block.md) <span class="fix-add">+11</span> <span class="fix-del">−12</span>: tinycss2 serializes a closing bracket inside an unclosed string in a block.
- [tinycss2](tinycss2-bad-string-newline.md) <span class="fix-add">+8</span> <span class="fix-del">−1</span>: tinycss2's bad-string placeholder gains a newline on every serialize/parse pass.
- [num2words](num2words-italian-scientific-float.md) <span class="fix-add">+6</span> <span class="fix-del">−1</span>: num2words raises IndexError for small or large Italian floats.
- [num2words](num2words-ukrainian-scientific-float.md) <span class="fix-add">+3</span> <span class="fix-del">−1</span>: num2words raises ValueError for small or large Ukrainian floats.
- [tinycss2](tinycss2-chromatic-adaptation.md) <span class="fix-add">+17</span> <span class="fix-del">−3</span>: tinycss2 converts xyz-d65 and Oklab colors to Lab without D65-to-D50 chromatic adaptation.
- [tinycss2](tinycss2-lightness-clamping.md) <span class="fix-add">+8</span> <span class="fix-del">−8</span>: tinycss2 does not clamp Lab/Oklab lightness or Oklch chroma at parse time.
- [tinycss2](tinycss2-hsl-negative-saturation.md) <span class="fix-add">+1</span> <span class="fix-del">−1</span>: tinycss2 leaves negative hsl() saturation unclamped.
- [tinycss2](tinycss2-rgb-clamping.md) <span class="fix-add">+2</span> <span class="fix-del">−2</span>: tinycss2 does not clamp out-of-range rgb() components at parse time.
- [tinycss2](tinycss2-device-cmyk-none.md) <span class="fix-add">+1</span> <span class="fix-del">−1</span>: tinycss2 crashes on valid device-cmyk() colors containing none.
- [tinycss2](tinycss2-empty-color-function.md) <span class="fix-add">+2</span> <span class="fix-del">−0</span>: tinycss2.parse_color crashes on an empty color() function.
- [tinycss2](tinycss2-mixed-rgb-components.md) <span class="fix-add">+4</span> <span class="fix-del">−3</span>: tinycss2 rejects modern rgb() colors that mix percentages and numbers.
- [tinycss2](tinycss2-uppercase-hue-units.md) <span class="fix-add">+4</span> <span class="fix-del">−4</span>: tinycss2 rejects uppercase CSS angle units in color functions.
- [tinycss2](tinycss2-alpha-none.md) <span class="fix-add">+9</span> <span class="fix-del">−4</span>: tinycss2 rejects the valid CSS Color 4 none keyword for alpha.
- [tinycss2](tinycss2-color-alpha-equality.md) <span class="fix-add">+2</span> <span class="fix-del">−1</span>: tinycss2 Color objects compare equal while ignoring alpha, breaking hashing.
- [pyotp](pyotp-invalid-counter.md) <span class="fix-add">+2</span> <span class="fix-del">−0</span>: pyotp.parse_uri accepts negative and oversized HOTP counters.
- [cpython](robotparser-encoded-slash.md) <span class="fix-add">+10</span> <span class="fix-del">−2</span>: urllib.robotparser decodes percent-encoded slashes when normalizing paths.
- [cpython](robotparser-url-fragment.md) <span class="fix-add">+1</span> <span class="fix-del">−1</span>: urllib.robotparser matches robots rules against URL fragments.
- [requests](requests-cidr-zero-mask.md) <span class="fix-add">+1</span> <span class="fix-del">−1</span>: requests.utils.is_valid_cidr rejects the valid /0 network mask.
- [furl](furl-invalid-host-chars.md) <span class="fix-add">+1</span> <span class="fix-del">−1</span>: furl accepts spaces and backslashes in hostnames without raising.
- [furl](furl-empty-port.md) <span class="fix-add">+1</span> <span class="fix-del">−1</span>: furl rejects an empty port even though RFC 3986 allows it.
- [cpython](email-utils-trailing-comma.md) <span class="fix-add">+3</span> <span class="fix-del">−1</span>: email.utils.getaddresses drops an address when a strict header has a trailing comma.
- [cpython](email-utils-subminute-offset.md) <span class="fix-add">+2</span> <span class="fix-del">−0</span>: email.utils.format_datetime emits a six-digit zone for sub-minute UTC offsets.
- [email-validator](email-validator-ascii-email-empty-local.md) <span class="fix-add">+1</span> <span class="fix-del">−1</span>: email-validator leaves ascii_email unset when an empty local part is allowed.
- [httpdate](httpdate-locale.md) <span class="fix-add">+5</span> <span class="fix-del">−1</span>: httpdate formats HTTP dates with locale-dependent weekday and month names.

## Round 2 — web

- [cpython](mimetypes-add-type-stale-extension.md): mimetypes.guess_extension returns a stale extension for a type after add_type remaps its extension.
- [cpython](mimetypes-add-type-case.md): mimetypes.add_type accepts uppercase types and extensions that guess_type and guess_extension cannot find.
- [httpx](httpx-headers-len.md): len(httpx.Headers) counts duplicate header lines instead of distinct keys.
- [httpx](httpx-queryparams-hash.md): Equal httpx.QueryParams objects have different hashes depending on parameter order.
- [httpx](httpx-url-port-range.md): httpx.URL accepts out-of-range ports such as 65536 and -1.
- [werkzeug](werkzeug-languageaccept-prefix.md): werkzeug LanguageAccept.best_match returns 'eng' instead of the supported 'en-US'.
- [werkzeug](werkzeug-headers-equality-duplicates.md): werkzeug Headers equality ignores duplicate header occurrences.
- [werkzeug](werkzeug-options-header-empty.md): parse_options_header discards parameters when the primary header value is empty.
- [werkzeug](werkzeug-authorization-scheme-case.md): werkzeug Authorization('Basic', ...) emits parameters instead of a Basic token.
- [werkzeug](werkzeug-authorization-missing-password.md): werkzeug Authorization for Basic auth encodes the literal password 'None' when no password is given.
- [urllib3](urllib3-url-authority-slash.md): urllib3 Url.url omits the // before an authority when there is no scheme, breaking userinfo round trips.
- [hyperlink](hyperlink-url-set-order.md): hyperlink URL.set inserts a new query parameter before the last existing parameter.
- [netaddr](netaddr-ipv4-conversion-range.md): netaddr .ipv4() converts unmappable IPv6 values into negative addresses instead of raising AddrConversionError.
- [netaddr](netaddr-ipv4-network-prefix.md): netaddr IPNetwork('::/0').ipv4() subtracts 96 from the prefix and raises AddrFormatError for a negative prefix.
- [rfc3986](rfc3986-validator-case.md): rfc3986 Validator rejects allowed schemes and hosts when the URI writes them in uppercase.
