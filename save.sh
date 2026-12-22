set -euo pipefail
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add data
git diff --cached --quiet && exit 0
git commit -m "$1"
git pull --rebase
git push
