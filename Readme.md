# How to Run

1. Install and set up. Install Python 3.12, Git and Ollama, then download the repo with git clone. Then  follow the README's Setup section: create the venv, run pip install -r requirements.txt, and run ollama pull qwen3.5:4b and ollama pull qwen3-embedding:0.6b (about 4 GB together).

2. Make your own .env. Copy .env.example to .env and set GITHUB_REPO=YousifElia/requests-review-demo. For GITHUB_TOKEN, create a fine-grained token on their own GitHub account with Public repositories (read-only) access.
That's enough to read and review the demo PRs.
Posting reviews or committing fixes needs write access, which only your token has, so you can't change the demo repo by accident.

3. Run it. .venv\Scripts\python scripts\check_setup.py, then .venv\Scripts\python -m prbot index, then .venv\Scripts\python -m prbot chat, and open
