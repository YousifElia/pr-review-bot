"""Phase 6 item 3: training data for a fine-tuned reviewer (distillation).

sources.py        pick functions from installed packages that are not the eval repo
edits.py          apply an edit to a function, compare two versions of code, build GitHub-style diffs
plant.py          ask a teacher model to add a bug (or a harmless edit) and keep only answers code can check
verify.py         a second look at each bug by the teacher, to drop edits that don't actually break anything
build_dataset.py  turn accepted answers into chat examples in the reviewer's exact prompt format
"""
