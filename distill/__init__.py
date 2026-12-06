"""Phase 6 item 3: training data for a fine-tuned reviewer (distillation).

sources.py        pick functions from installed packages that are not the eval repo
edits.py          apply an edit to a function, compare two versions of code, build GitHub-style diffs
plant.py          ask a teacher model to add a bug (or a harmless edit) and keep only answers code can check
verify.py         a second look at each bug by the teacher, to drop edits that don't actually break anything
retitle.py        rewrite each fix's pull request text so it can't give the answer away
tells.py          measure how often the pull request text alone tells a bug from its fix
build_dataset.py  turn accepted answers into chat examples in the reviewer's exact prompt format
embed_data.py     put the training file inside the training notebook, so it runs with no uploads
train_reviewer.ipynb    LoRA training on a free Colab/Kaggle GPU, exported as a GGUF
pr-reviewer.Modelfile   the trained model in Ollama, set up like qwen3.5:4b
"""
