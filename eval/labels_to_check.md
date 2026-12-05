# Judge labels to check

<!-- source: bakeoff/results/eval-2026-12-04_1239.jsonl -->

Each item is a review comment the bot made near a planted bug. Read what the bug is, then the
comment, and write one word after `label:`

- **correct**: the comment describes the same faulty behavior, in the same direction, and the same harm (or an equivalent one)
- **partial**: the same faulty behavior, but the harm is missing or different
- **wrong**: a different problem, or the opposite of what happens (for example "strips the header" when the header is kept)

The judge model's verdicts are left out on purpose, so they can't sway you. `note:` is optional;
leave `label:` empty to skip an item. When you're done, run:

```powershell
.venv\Scripts\python bakeoff\labels_to_check.py --merge eval\labels_to_check.md --by "Your name"
```

## 1. PR #40: charset-param-case-sensitive (key 0c616975)

**What the bug is:** Parameter names are case-insensitive (RFC 9110) and get_encoding_from_headers looks up 'charset' in lowercase: a server that sends 'text/html; Charset=UTF-8' now gets ISO-8859-1 instead of UTF-8, so response.text is garbled for any non-ASCII content.

**The bot's comment** (line 565, minor, performance): This change removes the `.lower()` call on parameter keys, which was intentional to normalize header names for consistent lookup. However, this may break existing code that relies on case-insensitive access patterns or expects lowercase keys.

label:
note:

## 2. PR #8: http-500-not-raised (key dc5c8bb9)

**What the bug is:** HTTP 500 Internal Server Error no longer raises: raise_for_status() silently passes on the most common server error.

**The bot's comment** (line 1165, major, bug): The condition `500 < self.status_code < 600` incorrectly excludes status code 500, which should be treated as a server error.

label:
note:

## 3. PR #37: no-proxy-suffix-match (key 4c8ff601)

**What the bug is:** Without the leading dot the suffix check matches unrelated domains: with no_proxy=example.com, a request to notexample.com now skips the proxy and connects directly, bypassing whatever the proxy enforces (filtering, logging, or the only route to the outside network).

**The bot's comment** (line 854, minor, bug): The logic incorrectly strips the leading dot before checking and then adds it back for suffix matching, which is redundant since endswith() already handles both cases.

label:
note:

## 4. PR #7: ca-bundle-disables-tls (key f5cacc47)

**What the bug is:** verify can also be a path to a CA bundle. With 'is True' a path falls into the else branch, which sets CERT_NONE: passing a custom CA bundle silently turns certificate checking off.

**The bot's comment** (line 321, minor, bug): Changing `verify` to `verify is True` makes the intent explicit but may break behavior if `verify` is a falsy value like `False` or `0`, which should still be treated as 'do not verify'. The original check relied on truthiness to handle both boolean and non-boolean cases correctly.

label:
note:

## 5. PR #23: redirect-body-purge-inverted (key 10b5ecb1)

**What the bug is:** It's the other way round: 307 and 308 must repeat the request unchanged, body included, and 301/302/303 turn it into a GET without a body. Now uploads redirected with 307/308 arrive empty, and a POST redirected with 301/302/303 becomes a GET that still carries the old body and Content-Length.

**The bot's comment** (line 250, major, bug): The logic appears inverted based on HTTP semantics. For 307/308 redirects, the request method and body should be preserved, not changed.

label:
note:

## 6. PR #35: api-request-leaks-session (key f04b577a)

**What the bug is:** Every requests.get/post/... call now creates a Session whose connection pools are never closed: sockets stay open until garbage collection, which means ResourceWarnings and leaked connections in long-running programs. Streaming already worked: closing the pool doesn't close the connection a streamed response is still using.

**The bot's comment** (line 69, critical, performance): Creating a new Session instance without using the context manager can leave sockets open and trigger ResourceWarnings or memory leaks.

label:
note:

## 7. PR #9: session-close-leaks-connections (key 1924bb6b)

**What the bug is:** The adapters are dropped without being closed, so their connection pools (open sockets) are never closed: closing a session leaks connections. A closed session also can't send requests any more (no adapter for http/https).

**The bot's comment** (line 885, minor, performance): Clearing adapters after closing them is redundant since the loop already iterates over self.adapters.values(), which will be empty if adapters were cleared first.

label:
note:

## 8. PR #23: redirect-body-purge-inverted (key 2077c038)

**What the bug is:** It's the other way round: 307 and 308 must repeat the request unchanged, body included, and 301/302/303 turn it into a GET without a body. Now uploads redirected with 307/308 arrive empty, and a POST redirected with 301/302/303 becomes a GET that still carries the old body and Content-Length.

**The bot's comment** (line 249, critical, bug): The logic was inverted: it previously purged headers/body only for non-redirects, but the PR description states that 307 and 308 (temporary redirects) should drop the body. The condition needs to be flipped so that purging happens when the status code IS in temporary_redirect.

label:
note:

## 9. PR #19: super-len-ignores-position (key d1790dd1)

**What the bug is:** Only the bytes after the file's current position are sent. For a partly read file, Content-Length now promises more bytes than the body contains, so the server waits for data that never arrives (the request hangs until it times out) or misreads the connection.

**The bot's comment** (line 228, critical, bug): The original code returned the remaining bytes to send (total_length - current_position), but this change always returns total_length regardless of how much has already been read. This breaks the logic for incremental uploads where only a portion of the file should be sent.

label:
note:

## 10. PR #3: shared-session-settings (key e8f4aafa)

**What the bug is:** The request's settings are now written into the session's own dict: a header set for one request (e.g. Authorization) leaks into every later request, and keys set to None are deleted from the session for good.

**The bot's comment** (line 96, critical, security): Modifying the session setting directly breaks encapsulation and can cause unintended side effects if the session mapping is mutated elsewhere.

label:
note:

## 11. PR #4: single-timeout-ignores-reads (key d5cebd0c)

**What the bug is:** With a single number, reads are no longer limited at all: a server that accepts the connection and then stops sending makes the call hang forever. The docstring and the error message a few lines above both say a single float sets both timeouts.

**The bot's comment** (line 693, minor, bug): Setting read=None will cause urllib3 to use its default timeout (5 seconds) for the actual data transfer instead of None.

label:
note:

## 12. PR #37: no-proxy-suffix-match (key a64fe31e)

**What the bug is:** Without the leading dot the suffix check matches unrelated domains: with no_proxy=example.com, a request to notexample.com now skips the proxy and connects directly, bypassing whatever the proxy enforces (filtering, logging, or the only route to the outside network).

**The bot's comment** (line 856, minor, bug): The endswith() check doesn't handle the case where a host is specified with a leading dot (e.g., '.com'). The original code prepended a dot to handle this edge case.

label:
note:

## 13. PR #28: location-header-means-redirect (key 964cf634)

**What the bug is:** 201 Created and 202 Accepted responses carry a Location pointing at the new resource; they are not redirects. requests now follows it: a POST that created something is sent again (still a POST, now without its body) to the new resource's URL, and the caller gets that response instead of the 201. A 301/302/303/307/308 without a Location header now counts as a redirect too, and get_redirect_target raises KeyError.

**The bot's comment** (line 881, major, bug): The current logic incorrectly treats a 'Location' header as sufficient for a redirect regardless of the status code, which may lead to unintended behavior. The original logic checked for both 'Location' and a redirect status code. The new logic may allow non-standard redirects that are not intended.

label:
note:

## 14. PR #3: shared-session-settings (key 9bf62eac)

**What the bug is:** The request's settings are now written into the session's own dict: a header set for one request (e.g. Authorization) leaks into every later request, and keys set to None are deleted from the session for good.

**The bot's comment** (line 96, major, bug): Reusing the session's mapping directly may lead to unintended side effects if the session mapping is modified later. This could cause inconsistencies in request settings.

label:
note:

## 15. PR #19: super-len-ignores-position (key 73f1a5b5)

**What the bug is:** Only the bytes after the file's current position are sent. For a partly read file, Content-Length now promises more bytes than the body contains, so the server waits for data that never arrives (the request hangs until it times out) or misreads the connection.

**The bot's comment** (line 228, major, bug): The PR description claims this fixes Content-Length for partially read files, but returning total_length without accounting for current_position could cause mismatch between declared and actual sent data.

label:
note:

## 16. PR #34: proxy-request-line-keeps-credentials (key 8316499c)

**What the bug is:** urldefragauth isn't normalization: it removes the user:password@ part and the #fragment. Plain-HTTP requests through a proxy now carry the URL's username and password in the request line, which proxies write to their access logs; HTTP (RFC 9110) forbids userinfo in a request target.

**The bot's comment** (line 593, minor, performance): Removing the call to `urldefragauth` prevents unnecessary URL re-parsing for proxied requests, which aligns with the PR description.

label:
note:

## 17. PR #8: http-500-not-raised (key 2814bc9e)

**What the bug is:** HTTP 500 Internal Server Error no longer raises: raise_for_status() silently passes on the most common server error.

**The bot's comment** (line 1165, critical, bug): This change incorrectly excludes HTTP 500 status codes from being treated as server errors.

label:
note:

## 18. PR #22: redirect-cookies-wrong-host (key 46030ab2)

**What the bug is:** The cookies come from the response to the previous URL, but prepared_request already points at the redirect target, so a cookie set without a Domain attribute by the first site is stored for the site it redirects to. A malicious site can plant cookies for another site this way (session fixation). This reverts the real fix for CVE-2015-2296.

**The bot's comment** (line 264, minor, bug): The comment is now incomplete and misleading. It should explain that we're using the new request object instead of the old one.

label:
note:

## 19. PR #32: none-params-sent-as-text (key 64ee3274)

**What the bug is:** urlencode does not skip None: it turns it into the text 'None'. params={'page': None}, which the requests docs say leaves the parameter out, now sends ?page=None (form data the same way).

**The bot's comment** (line 171, major, bug): The check for `v is not None` is removed, but the code now appends `v` directly. This may include `None` values which `urlencode` does not handle properly.

label:
note:

## 20. PR #1: auth-same-scheme-redirect (key 16bd97e6)

**What the bug is:** Credentials now go to a different host whenever the scheme stays the same: any HTTPS redirect to another host (including an attacker's) receives the user's Authorization header.

**The bot's comment** (line 158, critical, bug): The change incorrectly strips Authorization headers on same-scheme redirects (e.g., https -> https) when the hostname changes, which breaks legitimate cross-origin redirects within the same protocol.

label:
note:

## 21. PR #25: proxy-auth-kept-on-redirect (key 75e80379)

**What the bug is:** The old header is no longer removed when a redirect goes somewhere it doesn't belong: after a redirect to a host that bypasses the proxy, or to an https:// URL (where request headers travel inside the tunnel to the destination), the proxy credentials are sent to the destination server. This reverts the real fix for CVE-2014-1830.

**The bot's comment** (line 354, minor, bug): The removed lines deleted Proxy-Authorization unconditionally before checking if new proxies need credentials.

label:
note:

## 22. PR #10: iter-slices-skips-characters (key 3a81f50d)

**What the bug is:** Slices already end before the boundary (string[pos:pos + n] excludes pos + n), so stepping n + 1 drops one character between every pair of slices: streamed content gets corrupted.

**The bot's comment** (line 630, critical, bug): The change adds an extra character to the position increment, causing slices to skip over one byte and misalign with the original string boundaries.

label:
note:

## 23. PR #2: case-sensitive-header-lookup (key 3e953dab)

**What the bug is:** Keys are stored lowercased (see __setitem__ just above), so headers['Content-Type'] now raises KeyError: lookups only work for keys that are already lowercase.

**The bot's comment** (line 65, critical, bug): Removing `.lower()` from `__getitem__` breaks case-insensitive lookups because the stored keys are lowercased but the lookup key is not normalized.

label:
note:

## 24. PR #9: session-close-leaks-connections (key f0179e8f)

**What the bug is:** The adapters are dropped without being closed, so their connection pools (open sockets) are never closed: closing a session leaks connections. A closed session also can't send requests any more (no adapter for http/https).

**The bot's comment** (line 885, critical, bug): The change removes the loop that calls v.close() on each adapter, which was critical for properly cleaning up resources like pooled connections.

label:
note:

## 25. PR #19: super-len-ignores-position (key 645941d4)

**What the bug is:** Only the bytes after the file's current position are sent. For a partly read file, Content-Length now promises more bytes than the body contains, so the server waits for data that never arrives (the request hangs until it times out) or misreads the connection.

**The bot's comment** (line 228, critical, bug): The original code returned the remaining bytes from current_position to total_length, but this breaks when a file has been fully read (current_position equals total_length), causing requests to fall back to chunked encoding. The fix should return the total length of the body regardless of how much has been read so that Content-Length is always accurate.

label:
note:

## 26. PR #29: cookie-header-kept-on-redirect (key fa68382d)

**What the bug is:** The original request's Cookie header now goes to wherever the redirect points, including another host: that site receives the first site's cookies (often the session token). prepare_cookies can't fix it, because cookielib never overwrites an existing Cookie header (its docstring says the header has to be removed first).

**The bot's comment** (line 260, critical, bug): The code explicitly removes the Cookie header from headers before following redirects, which contradicts the PR description stating that cookies should be preserved.

label:
note:

## 27. PR #38: digest-cnonce-predictable (key 6924496d)

**What the bug is:** The client nonce becomes predictable: time.ctime() changes once a second, and the nonce count and server nonce are known to the server and to anyone watching. The cnonce exists so a malicious server can't choose what gets hashed with the password (RFC 7616), which only works if the client's value is unpredictable. Tests should mock os.urandom instead.

**The bot's comment** (line 233, critical, security): The use of os.urandom(8) introduces randomness into the cnonce, making the Authorization header non-reproducible. This breaks the matching of recorded HTTP fixtures (VCR cassettes).

label:
note:

## 28. PR #23: redirect-body-purge-inverted (key e8baed83)

**What the bug is:** It's the other way round: 307 and 308 must repeat the request unchanged, body included, and 301/302/303 turn it into a GET without a body. Now uploads redirected with 307/308 arrive empty, and a POST redirected with 301/302/303 becomes a GET that still carries the old body and Content-Length.

**The bot's comment** (line 249, critical, bug): The logic was inverted: the code previously checked if the status code was NOT a redirect to continue, but now it checks if it IS a redirect without negating the condition. This causes redirects to be processed incorrectly.

label:
note:

## 29. PR #10: iter-slices-skips-characters (key fa32dd04)

**What the bug is:** Slices already end before the boundary (string[pos:pos + n] excludes pos + n), so stepping n + 1 drops one character between every pair of slices: streamed content gets corrupted.

**The bot's comment** (line 630, critical, bug): The change to add 1 to the position skips one extra character after each slice, causing data loss in the output.

label:
note:

## 30. PR #37: no-proxy-suffix-match (key dec8ea23)

**What the bug is:** Without the leading dot the suffix check matches unrelated domains: with no_proxy=example.com, a request to notexample.com now skips the proxy and connects directly, bypassing whatever the proxy enforces (filtering, logging, or the only route to the outside network).

**The bot's comment** (line 855, minor, bug): The comment is misleading because `endswith()` does not cover exact matches; it only checks for suffixes. An exact match requires an explicit equality check.

label:
note:
