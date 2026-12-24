# Data policy

This repository is public. It contains code, documentation and one fictional demo ECU.

Not in here: diagnostic databases of manufacturers or their tools, catalogues and profiles extracted from them, DBC files of
manufacturers, session logs, CAN logs, VINs. They live in `private/`, which Git ignores.

Three barriers:

1. `.gitignore` excludes `private/` and the known file types.
2. `tools/check_no_vendor_data.py` works with allow lists for folders and file types and looks for archive formats,
   database object names and VINs. Git hooks run it before each commit and push: `git config core.hooksPath .githooks`.
3. CI runs the same check over the whole history.

The check knows patterns, not meaning. Whoever adds a file still decides whether it may be published.
