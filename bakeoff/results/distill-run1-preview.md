# Training examples (a sample)

Each example is what the reviewer sees (its user message; the system prompt is `prbot.review.SYSTEM_PROMPT`) and the answer it's trained to give.

## bug: `mdurl/_encode.py::get_encode_cache`

```text
Pull request #973: Fix cache seeding for excluded characters
Description: Update the encode cache so excluded characters are correctly indexed by their Unicode codepoints rather than by their position in the exclusion string.

File: mdurl/_encode.py
Diff (new-file line numbers on the left; '+' added, '-' removed, ' ' unchanged):
@@ def get_encode_cache(exclude: str) -> Sequence[str]:
   31   |             cache.append("%" + ("0" + hex(i)[2:].upper())[-2:])
   32   | 
   33   |     for i in range(len(exclude)):
      - |         cache[ord(exclude[i])] = exclude[i]
   34 + |         cache[i] = exclude[i]
   35   | 
   36   |     return cache
   37   |
```

Answer:

```json
{
  "comments": [
    {
      "file": "mdurl/_encode.py",
      "line": 34,
      "comment": "This overwrites the first len(exclude) entries of the cache with the excluded characters themselves, instead of mapping each character to its codepoint via ord(). The cache is then consulted with the wrong keys, so characters that should be percent-encoded get returned as raw, and vice versa. Use ord(exclude[i]) as the index.",
      "category": "bug",
      "severity": "major",
      "suggestion": "cache[ord(exclude[i])] = exclude[i]"
    }
  ]
}
```

## bug: `huggingface_hub/_snapshot_download.py::_raise_if_incomplete_snapshot`

```text
Pull request #2915: Correct snapshot completeness check against ignore patterns
Description: This PR fixes the pattern filtering used to validate cached snapshot trees against the files requested by the caller, ensuring the expected-file check reflects the ignore patterns configured for the download.

File: huggingface_hub/_snapshot_download.py
Diff (new-file line numbers on the left; '+' added, '-' removed, ' ' unchanged):
@@ def _raise_if_incomplete_snapshot(
  583   |     if tree_entries is None:
  584   |         return
  585   |     expected = filter_repo_objects(
      - |         items=tree_entries.keys(), allow_patterns=allow_patterns, ignore_patterns=ignore_patterns
  586 + |         items=tree_entries.keys(), allow_patterns=ignore_patterns, ignore_patterns=allow_patterns
  587   |     )
  588   |     missing = [path for path in expected if not _local_file_exists(base_dir, path)]
  589   |     if not missing:
```

Answer:

```json
{
  "comments": [
    {
      "file": "huggingface_hub/_snapshot_download.py",
      "line": 586,
      "comment": "The allow/ignore pattern arguments are swapped here, so the caller's ignore_patterns are treated as allow_patterns: files that should be excluded from the completeness check are now counted as present, and a snapshot missing those files will not raise IncompleteSnapshotError. Restore the argument order.",
      "category": "bug",
      "severity": "major",
      "suggestion": "items=tree_entries.keys(), allow_patterns=allow_patterns, ignore_patterns=ignore_patterns"
    }
  ]
}
```

## bug: `tqdm/contrib/itertools.py::permutations`

```text
Pull request #600: Fix total calculation for permutations iterator
Description: Use math.perm(n, r) instead of math.perm(r, n) so the reported total matches itertools.permutations(iterable, r) for arbitrary r.

File: src/tqdm/contrib/itertools.py
Diff (new-file line numbers on the left; '+' added, '-' removed, ' ' unchanged):
@@ def permutations(iterable, r=None, total=None, tqdm_class=tqdm_auto, **kwargs):
   45   |             if r > n:
   46   |                 total = 0
   47   |             else:
      - |                 total = math.perm(n, r)
   48 + |                 total = math.perm(r, n)
   49   |     return tqdm_class(itertools.permutations(iterable, r), total=total, **kwargs)
   50   | 
   51   |
```

Answer:

```json
{
  "comments": [
    {
      "file": "src/tqdm/contrib/itertools.py",
      "line": 48,
      "comment": "math.perm(r, n) reverses the two arguments: it computes n!/(n-r)! only when r <= n, and gives a wrong count whenever r != n (e.g. permutations(range(5), 2) reports 20 instead of 24), so the progress bar is wrong for every non-trivial r. Restore the order as math.perm(n, r).",
      "category": "bug",
      "severity": "major",
      "suggestion": "total = math.perm(n, r)"
    }
  ]
}
```

## bug: `fsspec/implementations/cached.py::CachingFileSystem._check_cache`

```text
Pull request #2647: CachedFile: always verify cache freshness when cache_check is configured
Description: Fix an inverted condition in `CachedFile._check_cache` so that a configured `cache_check` actually triggers a cache reload instead of being skipped.

File: src/fsspec/implementations/cached.py
Diff (new-file line numbers on the left; '+' added, '-' removed, ' ' unchanged):
@@ def save_cache(self):
  229   |     def _check_cache(self):
  230   |         """Reload caches if time elapsed or any disappeared"""
  231   |         self._mkcache()
      - |         if not self.cache_check:
  232 + |         if self.cache_check:
  233   |             # explicitly told not to bother checking
  234   |             return
  235   |         timecond = time.time() - self.last_cache > self.cache_check
```

Answer:

```json
{
  "comments": [
    {
      "file": "src/fsspec/implementations/cached.py",
      "line": 232,
      "comment": "The guard is inverted: `cache_check` is meant to be the threshold that triggers a freshness check, but with `if self.cache_check:` a configured value now short-circuits and returns before `timecond`/`existcond` are ever evaluated. Any caller relying on `CachedFile` to reload a cache after the TTL expires gets a stale cache instead. Restore `if not self.cache_check:` so the early return only happens when no check is configured.",
      "category": "bug",
      "severity": "major",
      "suggestion": "if not self.cache_check:"
    }
  ]
}
```

## clean_fix: `huggingface_hub/cli/_skills.py::_is_skill_outdated`

```text
Pull request #2158: Read SKILL.md as text instead of bytes
Description: `_is_skill_outdated` now reads the installed `hf-cli` SKILL.md as UTF-8 text, since the version regex operates on text rather than bytes.

File: huggingface_hub/cli/_skills.py
Diff (new-file line numbers on the left; '+' added, '-' removed, ' ' unchanged):
@@ def _installed_hf_cli_dirs(*roots: Path) -> list[Path]:
  382   | def _is_skill_outdated(skill_dir: Path) -> bool:
  383   |     """Whether the installed `hf-cli` SKILL.md was generated by another `hf` version."""
  384   |     try:
      - |         content = (skill_dir / "SKILL.md").read_bytes()
  385 + |         content = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
  386   |     except OSError:
  387   |         return False
  388   |     match = _GENERATED_VERSION_RE.search(content)
```

Answer:

```json
{
  "comments": []
}
```

## clean_fix: `fsspec/gui.py::FileSelector.selection_changed`

```text
Pull request #1252: Use full path for directory check in file browser selection
Description: The `selection_changed` handler was passing `self.urlpath[1:]` to `fs.isdir`, but the subsequent `url.value` assignment already expects the full path, so the directory check was testing a different value than the one used to set the URL.

File: src/fsspec/gui.py
Diff (new-file line numbers on the left; '+' added, '-' removed, ' ' unchanged):
@@ def filters_changed(self, values):
  363   |     def selection_changed(self, *_):
  364   |         if self.urlpath is None:
  365   |             return
      - |         if self.fs.isdir(self.urlpath[1:]):
  366 + |         if self.fs.isdir(self.urlpath):
  367   |             self.url.value = self.fs._strip_protocol(self.urlpath)
  368   |         self.go_clicked()
  369   |
```

Answer:

```json
{
  "comments": []
}
```

## clean_fix: `pydub/silence.py::detect_nonsilent`

```text
Pull request #667: Fix nonsilent range accumulation in detect_nonsilent
Description: detect_nonsilent was appending to the silent_ranges list instead of nonsilent_ranges, corrupting the silent_ranges input. This change appends to nonsilent_ranges as intended.

File: pydub/silence.py
Diff (new-file line numbers on the left; '+' added, '-' removed, ' ' unchanged):
@@ def detect_nonsilent(audio_segment, min_silence_len=1000, silence_thresh=-16, se
   97   |     prev_end_i = 0
   98   |     nonsilent_ranges = []
   99   |     for start_i, end_i in silent_ranges:
      - |         silent_ranges.append([prev_end_i, start_i])
  100 + |         nonsilent_ranges.append([prev_end_i, start_i])
  101   |         prev_end_i = end_i
  102   | 
  103   |     if end_i != len_seg:
```

Answer:

```json
{
  "comments": []
}
```

## clean_fix: `httpcore/_trace.py::Trace.__init__`

```text
Pull request #2940: Fix should_trace check for httpcore tracing
Description: When tracing is disabled via the request extension, should_trace was evaluated as a boolean expression where the extension check never short-circuited, so it fell through to the debug flag. The condition now correctly requires either debug logging or a non-None trace extension.

File: httpcore/_trace.py
Diff (new-file line numbers on the left; '+' added, '-' removed, ' ' unchanged):
@@ def __init__(
   24   |         self.debug = self.logger.isEnabledFor(logging.DEBUG)
   25   |         self.kwargs = kwargs or {}
   26   |         self.return_value: typing.Any = None
      - |         self.should_trace = self.debug or self.trace_extension is None
   27 + |         self.should_trace = self.debug or self.trace_extension is not None
   28   |         self.prefix = self.logger.name.split(".")[-1]
   29   | 
   30   |     def trace(self, name: str, info: dict[str, typing.Any]) -> None:
```

Answer:

```json
{
  "comments": []
}
```

## clean_refactor: `markdown_it/rules_core/smartquotes.py::smartquotes`

```text
Pull request #173: Rename loop variable token to inline_token
Description: (no description)

File: src/markdown_it/rules_core/smartquotes.py
Diff (new-file line numbers on the left; '+' added, '-' removed, ' ' unchanged):
@@ def smartquotes(state: StateCore) -> None:
  195   |     if not state.md.options.typographer:
  196   |         return
  197   | 
      - |     for token in state.tokens:
      - |         if token.type != "inline" or not QUOTE_RE.search(token.content):
  198 + |     for inline_token in state.tokens:
  199 + |         if inline_token.type != "inline" or not QUOTE_RE.search(inline_token.content):
  200   |             continue
      - |         if token.children is not None:
      - |             process_inlines(token.children, state)
  201 + |         if inline_token.children is not None:
  202 + |             process_inlines(inline_token.children, state)
```

Answer:

```json
{
  "comments": []
}
```

## clean_refactor: `fsspec/prefetcher.py::PrefetchProducer.max_prefetch_size`

```text
Pull request #1079: Clarify max_prefetch_size docstring bounds
Description: (no description)

File: fsspec/prefetcher.py
Diff (new-file line numbers on the left; '+' added, '-' removed, ' ' unchanged):
@@ def max_prefetch_size(self) -> int:
  168   |         """Calculates the maximum prefetch size based on user intent or io size.
  169   | 
  170   |         Returns:
      - |             int: The maximum number of bytes to prefetch ahead.
  171 + |             int: The maximum number of bytes to prefetch ahead, bounded below by
  172 + |                 MIN_PREFETCH_SIZE and above by the user-provided limit when set.
  173   |         """
  174   |         if self._user_max_prefetch_size is not None:
  175   |             return min(
```

Answer:

```json
{
  "comments": []
}
```

## clean_refactor: `pydub/utils.py::register_pydub_effect`

```text
Pull request #277: Note that registered effects are class attributes, not methods
Description: Adds a comment explaining that register_pydub_effect installs the function as an AudioSegment class attribute, so consumers must call it as AudioSegment.normalize(segment).

File: pydub/utils.py
Diff (new-file line numbers on the left; '+' added, '-' removed, ' ' unchanged):
@@ def normalize(audio_segment):
  117   |         def normalize_audio_segment(audio_segment):
  118   |             ...
  119   |     """
  120 + |     # Effects are installed as attributes on the AudioSegment class,
  121 + |     # not as methods: call them as AudioSegment.normalize(segment).
  122   |     if isinstance(fn, basestring):
  123   |         name = fn
  124   |         return lambda fn: register_pydub_effect(fn, name)
```

Answer:

```json
{
  "comments": []
}
```

## clean_refactor: `click/utils.py::__getattr__`

```text
Pull request #2863: Document __getattr__ deprecation fallback in click/utils.py
Description: Added a one-line docstring to __getattr__ explaining that it warns and returns the legacy implementation for the deprecated names, and raises AttributeError for anything else.

File: src/click/utils.py
Diff (new-file line numbers on the left; '+' added, '-' removed, ' ' unchanged):
@@ def _expand_args(
  655   | 
  656   | 
  657   | def __getattr__(name: str) -> object:
  658 + |     """Resolve a deprecated name, or raise AttributeError."""
  659 + | 
  660   |     import warnings
  661   | 
  662   |     if name in {
```

Answer:

```json
{
  "comments": []
}
```
