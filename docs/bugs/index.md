# Bugs

- [cpython](robotparser-encoded-slash.md): urllib.robotparser decodes percent-encoded slashes when normalizing paths.
- [cpython](robotparser-url-fragment.md): urllib.robotparser matches robots rules against URL fragments.
- [python-multipart](python-multipart-strict-final-field.md): python-multipart's strict querystring parser accepts a final field with no equals sign.
- [requests](requests-urldefragauth-schemeless.md): requests.utils.urldefragauth corrupts a schemeless host:port URL.
- [requests](requests-cidr-zero-mask.md): requests.utils.is_valid_cidr rejects the valid /0 network mask.
- [furl](furl-invalid-host-chars.md): furl accepts spaces and backslashes in hostnames without raising.
- [furl](furl-empty-port.md): furl rejects an empty port even though RFC 3986 allows it.
- [cpython](email-utils-trailing-comma.md): email.utils.getaddresses drops an address when a strict header has a trailing comma.
- [cpython](email-utils-subminute-offset.md): email.utils.format_datetime emits a six-digit zone for sub-minute UTC offsets.
- [email-validator](email-validator-ascii-email-empty-local.md): email-validator leaves ascii_email unset when an empty local part is allowed.
- [iso8601](iso8601-trailing-colon-timezone.md): iso8601 accepts a timezone offset ending in a dangling colon.
- [iso8601](iso8601-trailing-newline.md): iso8601.parse_date accepts a trailing newline after an ISO 8601 timestamp.
- [httpdate](httpdate-unicode-digits.md): httpdate accepts non-ASCII digits in HTTP dates.
- [httpdate](httpdate-trailing-newline.md): httpdate accepts an HTTP date followed by a trailing newline.
- [httpdate](httpdate-locale.md): httpdate formats HTTP dates with locale-dependent weekday and month names.
